"""④ 第 4 步：回溯（§7.3）。命中 qid → 所属事件 → 所属帖子，取出整篇帖子的全部事件与题目。

帖子原文页只用这一步的结果，**不经过生成**（防幻觉边界）。
概括由结构化字段按模板拼出，字段注明来源，未披露的标「未披露」。
排序：命中题数（降序）→ 发布时间（新优先）→ 信息完整度。
"""
from __future__ import annotations

from domain.models import Event
from domain.schemas import EventSummary, EventView, PostView, QuestionHit, QuestionView

UNK = "未披露"


def event_summary(e: Event, company_name=None) -> EventSummary:
    return EventSummary(company=e.company_raw or company_name or UNK, role=e.role_raw or UNK, level=e.level or UNK,
                        round=e.round or UNK, duration=e.duration or UNK, outcome=e.outcome or UNK,
                        outcome_src=e.outcome_src or UNK, background=e.background_text or UNK,
                        background_src=e.background_src or UNK)


def summary_text(s: EventSummary) -> str:
    """模板拼接，不经过模型。"""
    head = " · ".join([s.company, s.role, s.level, s.round, s.duration])
    out = f"{head} · 结果：{s.outcome}" + (f"（来源：{s.outcome_src}）" if s.outcome != UNK else "")
    out += f" · 背景：{s.background}" + (f"（来源：{s.background_src}）" if s.background != UNK else "")
    return out


def completeness(events: list[Event]) -> int:
    return sum(int(bool(e.round)) + int(bool(e.background_text)) + int(e.outcome != UNK) for e in events)


def build_post_view(post_id: str, store, hit_qids: set[str] = frozenset()) -> PostView:
    post = store.get_post(post_id)
    doc = store.get_canonical(post_id)
    events = store.get_events(post_id)
    qs = store.get_questions(post_id=post_id)
    views = []
    for e in events:
        s = event_summary(e)
        qv = []
        for q in [q for q in qs if q.event_id == e.event_id]:
            src = {"type": "body"}
            if doc and q.line_start < len(doc.line_map):
                ref = doc.line_map[q.line_start]
                src = {"type": ref.src, **({"img_idx": ref.img_idx} if ref.src == "ocr" else {})}
            qv.append(QuestionView(qid=q.qid, original_no=q.original_no, text=q.text, note_text=q.note_text,
                                   relation=q.relation, follow_up_of=q.follow_up_of, is_meta=q.is_meta,
                                   hit=q.qid in hit_qids, source=src))
        views.append(EventView(event_id=e.event_id, summary=s, summary_text=summary_text(s), questions=qv))
    return PostView(post_id=post_id, url=post.url if post else "", title=post.title if post else "",
                    publish_time=post.publish_time.strftime("%Y-%m-%d") if post and post.publish_time else None,
                    n_hits=sum(1 for q in qs if q.qid in hit_qids), completeness=completeness(events), events=views)


def backtrack(hits: list[QuestionHit], store) -> list[PostView]:
    by_post: dict[str, set[str]] = {}
    for h in hits:
        by_post.setdefault(h.post_id, set()).add(h.qid)
    posts = [build_post_view(pid, store, qids) for pid, qids in by_post.items()]
    posts.sort(key=lambda p: (-p.n_hits, -(int(p.publish_time.replace("-", "")) if p.publish_time else 0),
                              -p.completeness))
    return posts
