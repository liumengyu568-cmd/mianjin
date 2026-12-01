"""烘焙笔记本接口（单用户 MVP）。

GET    /api/v2/notes                  全部笔记（带来源、标签、是否找得回原文），可加 ?post_id=
POST   /api/v2/notes                  新建：{postId, companyId, block, start, end, quote, prefix, suffix, note}
PATCH  /api/v2/notes/{id}             修改想法：{note}
DELETE /api/v2/notes/{id}             删除
GET    /api/v2/notes/export.md        导出 Markdown（按公司 → 帖子分组）

原文保真：只能划帖子原文（面试问题 / 总结复盘 / 反问环节）；保存前用库里的原文逐字核对划中的文字，对不上就拒绝。
"""
from __future__ import annotations

import re
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from api.content import load_catalog, post_payload
from api.deps import get_deps
from domain.models import Note

router = APIRouter(prefix="/v2")

KINDS = {"questions": ("面试问题", "第 {} 题", "questionQids"),
         "reflection": ("总结复盘", "第 {} 段", None),
         "followups": ("反问环节", "第 {} 条", "followupQids")}
BLOCK_RX = re.compile(r"^(questions|reflection|followups):(\d{1,4})$")


def parse_block(block: str) -> tuple[str, int]:
    m = BLOCK_RX.match(block or "")
    if not m:
        raise ValueError("只能划帖子原文：面试问题、总结复盘或反问环节")
    return m.group(1), int(m.group(2))


def block_label(block: str) -> str:
    kind, i = parse_block(block)
    title, fmt, _ = KINDS[kind]
    return f"{title}{fmt.format(i + 1)}"


def block_text(payload: dict, block: str) -> Optional[str]:
    kind, i = parse_block(block)
    arr = payload.get(kind) or []
    return arr[i] if i < len(arr) else None


def resolve(payload: dict, block: str, start: int, end: int, quote: str) -> tuple[int, int]:
    """核对划中的文字确实是这一段的原文；位置偏了但原文唯一可找到时纠正位置。"""
    text = block_text(payload, block)
    if text is None:
        raise ValueError("这一段原文不存在")
    if not quote.strip():
        raise ValueError("划线内容为空")
    if 0 <= start < end <= len(text) and text[start:end] == quote:
        return start, end
    hits = [m.start() for m in re.finditer(re.escape(quote), text)]
    if not hits:
        raise ValueError("划中的文字和原文对不上")
    s = min(hits, key=lambda h: abs(h - start))
    return s, s + len(quote)


def relocate(payload: dict, n: Note) -> Optional[tuple[str, int, int]]:
    """前端改版或段落变化后重新找回原文：先在原段落找，再在全帖找（用前后文消歧）。找不到返回 None。"""
    try:
        return (n.block, *resolve(payload, n.block, n.start, n.end, n.quote))
    except ValueError:
        pass
    best = None
    for kind in KINDS:
        for i, text in enumerate(payload.get(kind) or []):
            for m in re.finditer(re.escape(n.quote), text):
                score = int(text[max(0, m.start() - len(n.prefix)):m.start()] == n.prefix) + \
                    int(text[m.end():m.end() + len(n.suffix)] == n.suffix)
                if best is None or score > best[0]:
                    best = (score, f"{kind}:{i}", m.start(), m.end())
    return best[1:] if best else None


def _company_names(deps) -> dict[str, str]:
    names = {c["id"]: c["name"] for c in load_catalog()}
    names["other"] = "其他公司"
    for c in deps.store.user_companies(include_removed=True):
        names[c.id] = c.name
    return names


def note_view(n: Note, payload: Optional[dict], names: dict, title: str) -> dict:
    loc = relocate(payload, n) if payload else None
    block, start, end = loc if loc else (n.block, n.start, n.end)
    return {"id": n.id, "postId": n.post_id, "postTitle": title, "companyId": n.company_id,
            "companyName": names.get(n.company_id, n.company_id or "未知公司"), "block": block,
            "label": block_label(block), "qid": n.qid, "start": start, "end": end, "quote": n.quote,
            "note": n.note, "stale": loc is None,
            "createdAt": n.created_at.strftime("%Y-%m-%d %H:%M") if n.created_at else None,
            "updatedAt": n.updated_at.strftime("%Y-%m-%d %H:%M") if n.updated_at else None}


def list_notes(post_id: Optional[str] = None) -> list[dict]:
    d = get_deps()
    names = _company_names(d)
    cache: dict[str, tuple[Optional[dict], str]] = {}
    out = []
    for n in d.store.notes(post_id):
        if n.post_id not in cache:
            post = d.store.get_post(n.post_id)
            cache[n.post_id] = (post_payload(d.store, post) if post else None, post.title if post else "（帖子已不在库中）")
        payload, title = cache[n.post_id]
        out.append(note_view(n, payload, names, title))
    return out


class NoteIn(BaseModel):
    postId: str
    companyId: str = ""
    block: str
    start: int
    end: int
    quote: str
    prefix: str = ""
    suffix: str = ""
    note: str = ""


class NotePatch(BaseModel):
    note: str


@router.get("/notes")
def get_notes(post_id: Optional[str] = None):
    return list_notes(post_id)


@router.post("/notes")
def create_note(req: NoteIn):
    d = get_deps()
    post = d.store.get_post(req.postId)
    if not post:
        raise HTTPException(404, "帖子不存在")
    payload = post_payload(d.store, post)
    if not payload:
        raise HTTPException(400, "这篇帖子还没有整理好的原文")
    try:
        start, end = resolve(payload, req.block, req.start, req.end, req.quote)
    except ValueError as e:
        raise HTTPException(400, str(e))
    kind, i = parse_block(req.block)
    qid_field = KINDS[kind][2]
    qids = payload.get(qid_field) or [] if qid_field else []
    qid = qids[i] if i < len(qids) else None
    text = block_text(payload, req.block)
    n = d.store.add_note(Note(post_id=req.postId, company_id=req.companyId[:40], block=req.block, qid=qid,
                              start=start, end=end, quote=text[start:end],
                              prefix=text[max(0, start - 20):start], suffix=text[end:end + 20],
                              note=req.note.strip()[:2000]))
    return note_view(n, payload, _company_names(d), post.title)


@router.patch("/notes/{nid}")
def patch_note(nid: int, req: NotePatch):
    n = get_deps().store.update_note(nid, note=req.note.strip()[:2000])
    if not n:
        raise HTTPException(404, "笔记不存在")
    return {"ok": True, "id": nid, "note": n.note}


@router.delete("/notes/{nid}")
def delete_note(nid: int):
    if not get_deps().store.delete_note(nid):
        raise HTTPException(404, "笔记不存在")
    return {"ok": True}


def to_markdown(notes: list[dict], now: Optional[datetime] = None) -> str:
    now = now or datetime.now()
    lines = ["# 烘焙笔记本", "", f"导出于 {now:%Y-%m-%d %H:%M} · 共 {len(notes)} 条", ""]
    by_company: dict[str, dict[str, list[dict]]] = {}
    for n in notes:
        by_company.setdefault(n["companyName"], {}).setdefault(n["postTitle"], []).append(n)
    for company, posts in by_company.items():
        lines += [f"## {company}", ""]
        for title, items in posts.items():
            lines += [f"### {title}", ""]
            for n in items:
                lines.append(f"> {n['quote']}".replace("\n", "\n> "))
                lines.append(">")
                lines.append(f"> —— {n['label']}{' · 原文位置已变化' if n['stale'] else ''}")
                lines.append("")
                if n["note"]:
                    lines += [n["note"], ""]
    return "\n".join(lines)


@router.get("/notes/export.md")
def export_markdown():
    md = to_markdown(list_notes())
    return PlainTextResponse(md, media_type="text/markdown; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename*=UTF-8''%E7%83%98%E7%84%99%E7%AC%94%E8%AE%B0%E6%9C%AC.md"})
