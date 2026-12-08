"""把库里已入库的面经转换成新前端（web/index.template.html）的 content-data 格式。

前端的数据形状（来自前端 Agent 的单文件 HTML）：
  {"companies": [{id, name, aliases, artCrops?, artSize?}],
   "posts": {company_id: [{id, title, date, reflection[], questions[], followups[], tags, imageCount, images[]}]}}

转换规则（只搬运、不改写；所有文字都来自规范原文）：
- questions：该帖所有题目原文（按出现顺序；多场面试依次排列）。前端会自己编号，所以去掉原文行首的题号，
  原始题号放在 questionNos 里备查；反问类题目放进 followups，单独一个「反问」二字的行不展示。
- reflection：正文里不属于任何题目的行（候选人的感受、时间线、轮次标题等），原样逐行。
- images：帖子里的内容图（不含头像图标），指向 /api/image/{post_id}/{idx}。
- 公司目录与插图裁剪参数来自 web/frontend-demo-content.json（前端交付的配置）；
  没有识别出公司的帖子归入「其他公司」。
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from domain.models import PostStatus
from infra.settings import ROOT
from infra.company_identity import canonical_company_id

CATALOG_FILE = ROOT / "web" / "frontend-demo-content.json"
ASSETS_FILE = ROOT / "web" / "frontend-assets.json"
ASSETS_PLACEHOLDER = "__MIANJIN_ASSETS_JSON__"
LEADING_NO = re.compile(r"^\s*(?:(\d{1,2})\s*[、.．)）]|[Qq](\d{1,2})[\s.:：、]?)\s*")
OTHER = {"id": "other", "name": "其他公司", "aliases": []}


def load_catalog(path: Path = CATALOG_FILE) -> list[dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("companies", [])
    except FileNotFoundError:
        return []


def strip_no(text: str) -> tuple[str, Optional[str]]:
    m = LEADING_NO.match(text)
    if not m:
        return text, None
    rest = text[m.end():]
    return (rest if rest.strip() else text), (m.group(1) or m.group(2))


def post_payload(store, post) -> Optional[dict]:
    doc = store.get_canonical(post.post_id)
    if doc is None:
        return None
    qs = sorted(store.get_questions(post_id=post.post_id), key=lambda q: (q.line_start, q.seq))
    covered = set()
    for q in qs:
        covered.update(range(q.line_start, q.line_end + 1))
    questions, nos, followups, q_qids, f_qids = [], [], [], [], []
    for q in qs:
        text, no = strip_no(q.text)
        if q.is_meta and "反问" in text:
            rest = re.sub(r"^\s*反问\s*[:：]?\s*", "", text)
            if rest.strip():
                followups.append(text)
                f_qids.append(q.qid)
            continue
        questions.append(text)
        nos.append(no)
        q_qids.append(q.qid)
    tags_line = re.compile(r"^(#\S+\s*)+$")
    reflection = [doc.lines[r.line] for r in doc.line_map
                  if r.src == "body" and r.line not in covered and not tags_line.match(doc.lines[r.line])]
    images = [f"/api/image/{post.post_id}/{im.idx}" for im in store.get_images(post.post_id)
              if not im.skipped and im.path]
    tags = json.loads(post.tags or "[]")
    return {"id": post.post_id, "title": post.title,
            "date": post.publish_time.strftime("%Y-%m-%d") if post.publish_time else None,
            "reflection": reflection, "questions": questions, "questionNos": nos, "followups": followups,
            "questionQids": q_qids, "followupQids": f_qids,
            "tags": " ".join("#" + t for t in tags), "imageCount": len(images), "images": images,
            "sourceUrl": post.url}


def user_company_entries(follow) -> list[dict]:
    """关注公司 → 前端公司条目。bake 字段供桥接脚本显示烤制状态；有插图才带 artCrops。"""
    out = []
    for st in (follow.statuses() if follow else []):
        entry = {"id": st["id"], "name": st["name"], "aliases": st["aliases"], "custom": True,
                 "bake": {k: st[k] for k in ("status", "done", "target", "ahead", "running", "queueState",
                                             "queueResumeAt")}}
        art = st.get("art") or {}
        if len(art.get("images", [])) == 2:
            entry.update(artImages=art["images"])
        elif art.get("image") and art.get("artCrops"):
            entry.update(artCrops=art["artCrops"], artSize=art.get("artSize", [1536, 1024]), artImage=art["image"])
        out.append(entry)
    return out


def build_content(store, catalog: Optional[list[dict]] = None, follow=None) -> dict:
    catalog = list(load_catalog() if catalog is None else catalog) + user_company_entries(follow)
    known = {c["id"] for c in catalog}
    # Preserve existing page/bookmark IDs while matching canonical event IDs.
    display_ids = {canonical_company_id(c['name'], c.get('aliases', [])): c['id']
                   for c in catalog}
    display_ids.pop(None, None)
    posts: dict[str, list[dict]] = {c["id"]: [] for c in catalog}
    hidden = store.hidden_posts()
    for post in store.posts_in_status(PostStatus.INDEXED):
        if post.post_id in hidden:
            continue
        payload = post_payload(store, post)
        if payload is None:
            continue
        cids = {e.company_id for e in store.get_events(post.post_id) if e.company_id}
        targets = sorted({c if c in known else display_ids[c] for c in cids
                          if c in known or c in display_ids}) or ["other"]
        for cid in targets:
            posts.setdefault(cid, []).append(payload)
    for lst in posts.values():
        lst.sort(key=lambda p: p["date"] or "", reverse=True)
    companies = list(catalog)
    if posts.get("other"):
        companies.append(dict(OTHER))
    return {"companies": companies, "posts": posts}


def load_assets(content: Optional[dict] = None, path: Path = ASSETS_FILE) -> dict:
    """前端素材表 + 关注公司的插图（前端按 illustration-<公司ID> 取图）。"""
    try:
        assets = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        assets = {}
    for c in (content or {}).get("companies", []):
        if c.get("artImage"):
            assets[f"illustration-{c['id']}"] = c["artImage"]
    return assets


def render_index(template: str, content: dict, placeholder: str = "__MIANJIN_CONTENT_JSON__",
                 assets: Optional[dict] = None) -> str:
    safe = lambda obj: json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")  # noqa: E731
    html = template.replace(placeholder, safe(content))
    if assets is not None:
        html = html.replace(ASSETS_PLACEHOLDER, safe(assets))
    return html
