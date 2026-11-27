"""③ 索引（§6.6）：写入 questions、events 两个 collection。删除再写入，保证重跑幂等。"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from domain.models import Event, Post, Question

Q_COL = "questions"
E_COL = "events"


def publish_ts(post: Optional[Post]) -> int:
    t = post.publish_time if post and post.publish_time else (post.crawl_time if post else None)
    return int((t or datetime(2000, 1, 1)).timestamp())


def context_prefix(e: Event, company_name: Optional[str] = None, role_name: Optional[str] = None) -> str:
    return f"[{company_name or e.company_raw or '未知公司'}｜{e.role_raw or role_name or '未知岗位'}｜{e.round or '未知轮次'}]"


def question_meta(q: Question, e: Event, ts: int) -> dict:
    return {"qid": q.qid, "post_id": q.post_id, "event_id": q.event_id, "company_id": e.company_id or "",
            "role_id": e.role_id or "", "level": e.level or "未披露", "publish_ts": ts, "outcome": e.outcome}


def index_post(post_id: str, store, vector, emb, names=None) -> int:
    """names: 可选 (company_id → 名称, role_id → 名称) 的函数对，用于向量文本前缀。"""
    post = store.get_post(post_id)
    events = {e.event_id: e for e in store.get_events(post_id)}
    qs = [q for q in store.get_questions(post_id=post_id) if not q.is_meta]
    ts = publish_ts(post)
    vector.delete(Q_COL, {"post_id": post_id})
    vector.delete(E_COL, {"post_id": post_id})
    cname = (names[0] if names else (lambda x: None))
    rname = (names[1] if names else (lambda x: None))
    if qs:
        docs = [f"{context_prefix(events[q.event_id], cname(events[q.event_id].company_id), rname(events[q.event_id].role_id))} {q.text}"
                for q in qs]
        vector.upsert(Q_COL, [q.qid for q in qs], emb.encode(docs),
                      [question_meta(q, events[q.event_id], ts) for q in qs], docs)
    if events:
        edocs, eids, emetas = [], [], []
        for e in events.values():
            first3 = [q.text for q in qs if q.event_id == e.event_id][:3]
            edocs.append(f"{context_prefix(e, cname(e.company_id), rname(e.role_id))} {e.background_text or ''} " + " ".join(first3))
            eids.append(e.event_id)
            emetas.append({"event_id": e.event_id, "post_id": post_id, "company_id": e.company_id or "",
                           "role_id": e.role_id or "", "level": e.level or "未披露", "publish_ts": ts})
        vector.upsert(E_COL, eids, emb.encode(edocs), emetas, edocs)
    return len(qs)
