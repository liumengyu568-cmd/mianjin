"""新前端（web/，水彩手写版）的接口：把搜索 Agent 的事件和结果转换成前端约定的格式。

约定见 docs/前端说明.md「后端对接契约」：
  POST /api/v2/search  → SSE：progress / relaxation / complete / error
  GET  /api/v2/post/{id} → 单个 Post（与搜索结果里的 posts[i] 同形）
只做格式转换，不改变任何原文文本；出处校验等规则仍在 agents/skills 层完成。
"""
from __future__ import annotations

import asyncio
import json
import threading
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from agents.rag_search_agent import run
from agents.rag_state import SearchState
from api.deps import get_deps
from domain.schemas import Answer, PostView
from skills.rag_backtrack import build_post_view

router = APIRouter(prefix="/v2")

UNK = "未披露"
# Agent 的步骤文字 → 前端 stage 与压杆进度（0–1）
STEP_STAGE = {"准备烤箱": ("understand", .05), "理解问题": ("understand", .12), "检索面经": ("retrieve", .32),
              "放宽条件重新检索": ("relax", .42), "整理总结": ("answer", .74)}


# ── 纯函数：格式转换（便于单测）──────────────────────────────

def _join(values: list[str]) -> str:
    vals = [v for v in dict.fromkeys(values) if v and v != UNK]
    return " / ".join(vals) if vals else UNK


def _where(value: str, title: str, tags: list[str]) -> str:
    """字段原文写法出自哪里：标题 / 标签 / 正文。"""
    if value == UNK:
        return UNK
    first = value.split(" / ")[0]
    if first in title:
        return "标题"
    if any(first in t or t in first for t in tags):
        return "标签"
    return "正文"


def post_to_front(p: PostView, title_tags: tuple[str, list[str]], base_url: str) -> dict:
    title, tags = title_tags
    sums = [e.summary for e in p.events]
    meta: dict = {}
    for key in ("company", "role", "round", "duration"):
        text = _join([getattr(s, key) for s in sums])
        meta[key] = {"text": text, "from": _where(text, title, tags)}
    for key, src in (("outcome", "outcome_src"), ("background", "background_src")):
        s = next((s for s in sums if getattr(s, key) != UNK), None)
        meta[key] = {"text": getattr(s, key), "from": getattr(s, src)} if s else {"text": UNK, "from": UNK}
    events = []
    # 原文没有题号时按场内顺序编号（仅用于「第 N 题」的出处标签，不改原文）
    qno = {q.qid: q.original_no or str(i + 1) for e in p.events for i, q in enumerate(e.questions)}
    for e in p.events:
        qs = []
        for q in e.questions:
            item = {"qid": q.qid, "no": qno[q.qid], "originalNo": q.original_no, "text": q.text,
                    "hit": q.hit, "meta": q.is_meta}
            if q.note_text:
                item["note"] = q.note_text
            if q.follow_up_of:
                # 前端直接展示 target，这里给可读文字；原始 qid 放 targetQid
                fu = q.follow_up_of
                label = f"第 {qno[fu]} 题" if fu in qno else fu
                item["followUp"] = {"target": label, "targetQid": fu if fu in qno else None, "relation": q.relation}
            if q.source.get("type") == "ocr" and q.source.get("img_idx") is not None:
                item["ocr"] = {"imageUrl": f"{base_url}/api/image/{p.post_id}/{q.source['img_idx']}"}
            qs.append(item)
        events.append({"id": e.event_id, "round": None if e.summary.round == UNK else e.summary.round,
                       "summary": e.summary_text, "questions": qs})
    return {"id": p.post_id, "title": p.title, "sourceUrl": p.url, "publishTime": p.publish_time,
            "metadata": meta, "events": events}


def _refine_query(query: str, action: dict, company_name) -> str:
    f = action.get("filters", {})
    if f.get("company_ids"):
        name = company_name(f["company_ids"][0]) or ""
        return query if name and name.lower() in query.lower() else f"{name} {query}".strip()
    if f.get("level"):
        return f"{query} {f['level']}"
    return query


def build_result(query: str, posts: list[dict], answer: Optional[Answer], relaxations: list[str],
                 refine_actions: list[dict], min_posts: int, company_name=lambda x: x,
                 notice: Optional[str] = None) -> dict:
    qid_post = {q["qid"]: p["id"] for p in posts for e in p["events"] for q in e["questions"]}
    months = sorted(p["publishTime"][:7] for p in posts if p.get("publishTime"))
    claims, analysis = [], []
    for b in (answer.blocks if answer else []):
        if b.kind == "AI分析":
            analysis.append(b.text)
            continue
        cites = [{"postId": qid_post[c.qid], "qid": c.qid} for c in b.citations if c.qid in qid_post]
        if cites:
            claims.append({"text": f"{b.kind}｜{b.text}", "citations": cites, "kind": b.kind})
    rel = list(relaxations) + ([notice] if notice else [])
    return {"title": query, "sampleCount": len(posts),
            "dateRange": {"start": months[0], "end": months[-1]} if months else None,
            "limitedEvidence": len(posts) < min_posts, "posts": posts, "claims": claims,
            "analysis": "\n\n".join(analysis) or None,
            "refinements": [{"label": a["label"], "query": _refine_query(query, a, company_name)}
                            for a in refine_actions],
            "relaxations": rel}


def post_sections(doc, events: list, questions: list, images: list, hit_qids: set[str], post_id: str,
                  base_url: str) -> list[dict]:
    """按出处分区的逐字原文：正文一区、每张图一区（附原图链接）。
    每行带它所属的题目 qid、是否命中、所在面试场次的开头标记；文字一律取自规范原文，不做任何改写。"""
    if doc is None:
        return []
    line_q: dict[int, list] = {}
    for q in questions:
        for ln in range(q.line_start, q.line_end + 1):
            line_q.setdefault(ln, []).append(q)
    ev_start = {}
    for e in events:
        label = " · ".join(x for x in (e.company_raw, e.round, e.duration) if x) or "面试记录"
        ev_start.setdefault(e.line_start, label)
    sections: list[dict] = []
    by_img: dict[int, dict] = {}
    for ref in doc.line_map:
        if ref.src == "title":
            continue
        qs = line_q.get(ref.line, [])
        line = {"n": ref.line, "text": doc.lines[ref.line], "qids": [q.qid for q in qs],
                "hit": any(q.qid in hit_qids for q in qs), "meta": bool(qs) and all(q.is_meta for q in qs),
                "event": ev_start.get(ref.line)}
        if ref.src == "body":
            if not sections or sections[-1]["kind"] != "body":
                sections.append({"kind": "body", "label": "正文", "lines": []})
            sections[-1]["lines"].append(line)
        else:
            sec = by_img.get(ref.img_idx)
            if sec is None:
                sec = by_img[ref.img_idx] = {"kind": "image", "label": f"图 {ref.img_idx + 1}", "imgIdx": ref.img_idx,
                                             "imageUrl": f"{base_url}/api/image/{post_id}/{ref.img_idx}", "lines": []}
            sec["lines"].append(line)
    for im in images:                       # 识别不出文字的内容图也展示出来；头像/图标（skipped）不展示
        if not im.skipped and im.idx not in by_img and im.path:
            by_img[im.idx] = {"kind": "image", "label": f"图 {im.idx + 1}", "imgIdx": im.idx,
                              "imageUrl": f"{base_url}/api/image/{post_id}/{im.idx}", "lines": []}
    return sections + [by_img[k] for k in sorted(by_img)]


def post_payload(store, pv: PostView, base_url: str) -> dict:
    out = post_to_front(pv, _title_tags(store, pv.post_id), base_url)
    hits = {q.qid for e in pv.events for q in e.questions if q.hit}
    out["sections"] = post_sections(store.get_canonical(pv.post_id), store.get_events(pv.post_id),
                                    store.get_questions(post_id=pv.post_id), store.get_images(pv.post_id),
                                    hits, pv.post_id, base_url)
    return out


# ── 接口 ─────────────────────────────────────────────────────

class SearchReq(BaseModel):
    query: str
    time_range: Literal["3m", "6m", "1y", "all"] = "6m"
    filters: Optional[dict] = None


def _title_tags(store, post_id: str) -> tuple[str, list[str]]:
    p = store.get_post(post_id)
    return (p.title, json.loads(p.tags or "[]")) if p else ("", [])


@router.post("/search")
async def search(req: SearchReq, request: Request):
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()
    base_url = str(request.base_url).rstrip("/")

    def put(event: str, data: dict):
        loop.call_soon_threadsafe(q.put_nowait, (event, data))

    def worker():
        posts: list[dict] = []
        relax: list[str] = []
        try:
            put("progress", {"stage": "understand", "message": "准备烤箱", "progress": .05})
            d = get_deps()

            def emit(event: str, **data):
                nonlocal posts, relax
                if event == "baking":
                    stage, prog = STEP_STAGE.get(data.get("step"), ("retrieve", .3))
                    put("progress", {"stage": stage, "message": f"正在{data.get('step')}", "progress": prog})
                elif event == "posts_ready":
                    relax = list(data.get("relax_log") or [])
                    for m in relax:
                        put("relaxation", {"message": m})
                    posts = [post_payload(d.store, PostView(**p), base_url)
                             for p in data["posts"]]
                    put("progress", {"stage": "backtrack", "message": f"找到 {len(posts)} 篇原帖", "progress": .55})
                elif event == "done":
                    if not data.get("empty"):
                        put("progress", {"stage": "validate", "message": "出处校验完成", "progress": .9})
                    ans = Answer(**data["answer"]) if data.get("answer") else None
                    put("complete", {"result": build_result(
                        req.query, posts, ans, relax, data.get("refine_actions") or [],
                        d.policies.judge.min_posts, d.normalizer.company_name)})
                elif event == "error":
                    # 总结失败不影响原文页：仍返回帖子，只是没有总结
                    put("complete", {"result": build_result(
                        req.query, posts, None, relax, [], d.policies.judge.min_posts, d.normalizer.company_name,
                        notice="总结暂时没有生成成功，可以先阅读帖子原文。")})

            run(SearchState(query=req.query, time_range=req.time_range, user_filters=req.filters or {}), emit, d)
        except Exception as e:  # noqa: BLE001
            put("error", {"message": f"烘烤遇到问题：{type(e).__name__}: {e}"})
        finally:
            loop.call_soon_threadsafe(q.put_nowait, None)

    threading.Thread(target=worker, daemon=True).start()

    async def gen():
        while True:
            item = await q.get()
            if item is None:
                break
            ev, data = item
            yield {"event": ev, "data": json.dumps(data, ensure_ascii=False, default=str)}

    return EventSourceResponse(gen())


@router.get("/post/{post_id}")
def get_post(post_id: str, request: Request):
    d = get_deps()
    if not d.store.get_post(post_id):
        raise HTTPException(404, "post not found")
    pv = build_post_view(post_id, d.store)
    return post_payload(d.store, pv, str(request.base_url).rstrip("/"))
