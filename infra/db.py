"""SQLite 存储（SQLModel）。所有数据库 IO 只出现在这里。"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from sqlalchemy import delete
from sqlmodel import Session, SQLModel, create_engine, select

from domain.models import (AskRecord, AppSetting, CardDecision, Company, Note, ScrapeTask, CanonicalDocRow, ChunkCache, Cluster, Event, Image, KeywordRun, OcrLine, Post,
                           PostStatus, Profile, Question, ReviewItem)
from domain.schemas import CanonicalDoc, LineRef, OcrLineData, RawPost
from infra import settings
from infra.image_paths import stored_image_path


class Store:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else settings.db_path()
        self.engine = create_engine(f"sqlite:///{self.path}", connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(self.engine)
        self._migrate()

    def _migrate(self) -> None:
        """旧库补列（create_all 不会给已存在的表加列）。"""
        from sqlalchemy import text
        adds = {"scrape_tasks": [("company_id", "VARCHAR"), ("priority", "INTEGER NOT NULL DEFAULT 0")]}
        with self.engine.begin() as conn:
            for table, cols in adds.items():
                have = {r[1] for r in conn.execute(text(f"PRAGMA table_info({table})"))}
                for name, typ in cols:
                    if name not in have:
                        conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {typ}"))

    def session(self) -> Session:
        return Session(self.engine, expire_on_commit=False)

    def save_ask(self, record):
        with self.session() as s:
            s.merge(record)
            s.commit()

    def get_ask(self, aid):
        with self.session() as s:
            return s.get(AskRecord, aid)

    def asks(self):
        with self.session() as s:
            return list(s.exec(select(AskRecord).order_by(AskRecord.created_at.desc())))

    # ── posts ────────────────────────────────────────────────
    def has_post(self, post_id: str) -> bool:
        with self.session() as s:
            return s.get(Post, post_id) is not None

    def insert_post(self, raw: RawPost, simhash: str = "") -> bool:
        """插入新帖；已存在返回 False（断点续抓、幂等）。"""
        with self.session() as s:
            if s.get(Post, raw.post_id):
                return False
            s.add(Post(post_id=raw.post_id, url=raw.url, title=raw.title, body=raw.body,
                       tags=json.dumps(raw.tags, ensure_ascii=False), author_id=raw.author_id,
                       publish_time=raw.publish_time, crawl_time=datetime.now(),
                       like_count=raw.like_count, collect_count=raw.collect_count,
                       comment_count=raw.comment_count, simhash=simhash,
                       status=PostStatus.SCRAPED, keyword=raw.keyword))
            s.commit()
            return True

    def get_post(self, post_id: str) -> Optional[Post]:
        with self.session() as s:
            return s.get(Post, post_id)

    def posts_in_status(self, status: str, limit: Optional[int] = None) -> list[Post]:
        with self.session() as s:
            q = select(Post).where(Post.status == status).order_by(Post.crawl_time)
            if limit:
                q = q.limit(limit)
            return list(s.exec(q))

    def all_posts(self) -> list[Post]:
        with self.session() as s:
            return list(s.exec(select(Post)))

    def set_status(self, post_id: str, status: str, version: str = "", error: str = "") -> None:
        with self.session() as s:
            p = s.get(Post, post_id)
            if p:
                p.status = status
                if version:
                    p.pipeline_version = version
                p.error = error
                s.add(p)
                s.commit()

    def set_error(self, post_id: str, stage: str, e: Exception) -> None:
        self.set_status(post_id, PostStatus.ERROR, error=f"[{stage}] {type(e).__name__}: {e}")

    def simhashes(self) -> list[tuple[str, str]]:
        with self.session() as s:
            return [(p.post_id, p.simhash) for p in s.exec(select(Post)) if p.simhash]

    def status_counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for p in self.all_posts():
            out[p.status] = out.get(p.status, 0) + 1
        return out

    # ── images / ocr ─────────────────────────────────────────
    def save_images(self, post_id: str, images: Iterable[Image]) -> None:
        with self.session() as s:
            for im in images:
                im.path = stored_image_path(im.path) if im.path else ""
                s.merge(im)
            s.commit()

    def get_images(self, post_id: str) -> list[Image]:
        with self.session() as s:
            return list(s.exec(select(Image).where(Image.post_id == post_id).order_by(Image.idx)))

    def save_ocr_lines(self, post_id: str, lines: list[OcrLineData]) -> None:
        with self.session() as s:
            s.exec(delete(OcrLine).where(OcrLine.post_id == post_id))
            for ln in lines:
                s.add(OcrLine(post_id=post_id, img_idx=ln.img_idx, line_no=ln.line_no, text=ln.text,
                              x0=ln.x0, y0=ln.y0, x1=ln.x1, y1=ln.y1, conf=ln.conf))
            s.commit()

    def get_ocr_lines(self, post_id: str) -> list[OcrLineData]:
        with self.session() as s:
            rows = s.exec(select(OcrLine).where(OcrLine.post_id == post_id)
                          .order_by(OcrLine.img_idx, OcrLine.line_no))
            return [OcrLineData(text=r.text, x0=r.x0, y0=r.y0, x1=r.x1, y1=r.y1, conf=r.conf,
                                img_idx=r.img_idx, line_no=r.line_no) for r in rows]

    # ── canonical ────────────────────────────────────────────
    def save_canonical(self, doc: CanonicalDoc) -> None:
        with self.session() as s:
            if s.get(CanonicalDocRow, doc.post_id):
                return  # 规范原文生成后只读
            s.add(CanonicalDocRow(post_id=doc.post_id, text=doc.text, text_hash=doc.text_hash,
                                  line_map=json.dumps([r.model_dump(exclude_none=True) for r in doc.line_map],
                                                      ensure_ascii=False)))
            s.commit()

    def get_canonical(self, post_id: str) -> Optional[CanonicalDoc]:
        with self.session() as s:
            row = s.get(CanonicalDocRow, post_id)
            post = s.get(Post, post_id)
        if not row:
            return None
        return CanonicalDoc(post_id=post_id, lines=row.text.split("\n"),
                            line_map=[LineRef(**r) for r in json.loads(row.line_map)],
                            text_hash=row.text_hash,
                            tags=json.loads(post.tags) if post and post.tags else [])

    # ── chunk cache ──────────────────────────────────────────
    def get_chunk_cache(self, post_id: str, version: str) -> Optional[ChunkCache]:
        with self.session() as s:
            return s.get(ChunkCache, (post_id, version))

    def save_chunk_cache(self, post_id: str, version: str, result_json: str, pt: int, ct: int) -> None:
        with self.session() as s:
            s.merge(ChunkCache(post_id=post_id, pipeline_version=version, result_json=result_json,
                               prompt_tokens=pt, completion_tokens=ct, created_at=datetime.now()))
            s.commit()

    def chunk_token_stats(self, version: str) -> dict:
        with self.session() as s:
            rows = list(s.exec(select(ChunkCache).where(ChunkCache.pipeline_version == version)))
        n = len(rows) or 1
        return {"n": len(rows), "avg_prompt": sum(r.prompt_tokens for r in rows) / n,
                "avg_completion": sum(r.completion_tokens for r in rows) / n}

    # ── events / questions ──────────────────────────────────
    def replace_events(self, post_id: str, events: list[Event], questions: list[Question]) -> None:
        with self.session() as s:
            s.exec(delete(Question).where(Question.post_id == post_id))
            s.exec(delete(Event).where(Event.post_id == post_id))
            for e in events:
                s.add(e)
            for q in questions:
                s.add(q)
            s.commit()

    def get_events(self, post_id: str) -> list[Event]:
        with self.session() as s:
            return list(s.exec(select(Event).where(Event.post_id == post_id).order_by(Event.seq)))

    def get_event(self, event_id: str) -> Optional[Event]:
        with self.session() as s:
            return s.get(Event, event_id)

    def get_questions(self, post_id: Optional[str] = None, event_id: Optional[str] = None) -> list[Question]:
        with self.session() as s:
            q = select(Question)
            if post_id:
                q = q.where(Question.post_id == post_id)
            if event_id:
                q = q.where(Question.event_id == event_id)
            return list(s.exec(q.order_by(Question.event_id, Question.seq)))

    def get_question(self, qid: str) -> Optional[Question]:
        with self.session() as s:
            return s.get(Question, qid)

    def all_events(self) -> list[Event]:
        with self.session() as s:
            return list(s.exec(select(Event)))

    def update_questions(self, qs: list[Question]) -> None:
        with self.session() as s:
            for q in qs:
                s.merge(q)
            s.commit()

    # ── clusters / profiles ─────────────────────────────────
    def all_clusters(self) -> list[Cluster]:
        with self.session() as s:
            return list(s.exec(select(Cluster)))

    def save_cluster(self, c: Cluster) -> None:
        with self.session() as s:
            s.merge(c)
            s.commit()

    def save_profile(self, p: Profile) -> None:
        with self.session() as s:
            s.merge(p)
            s.commit()

    def get_profile(self, company_id: str, role_id: str) -> Optional[Profile]:
        with self.session() as s:
            return s.get(Profile, (company_id, role_id))

    def all_profiles(self) -> list[Profile]:
        with self.session() as s:
            return list(s.exec(select(Profile)))

    # ── keyword runs ─────────────────────────────────────────
    def record_keyword_run(self, keyword: str, found: int, new: int) -> None:
        with self.session() as s:
            k = s.get(KeywordRun, keyword) or KeywordRun(keyword=keyword)
            k.runs += 1
            k.found = found
            k.new += new
            k.last_run = datetime.now()
            s.add(k)
            s.commit()

    def keyword_runs(self) -> dict[str, KeywordRun]:
        with self.session() as s:
            return {k.keyword: k for k in s.exec(select(KeywordRun))}

    # ── 抓取队列 ─────────────────────────────────────────────
    def enqueue(self, keywords: list[str], company_id: Optional[str] = None, priority: int = 0) -> list[ScrapeTask]:
        """已在排队/进行中的关键词不重复入队。"""
        with self.session() as s:
            active = {t.keyword for t in s.exec(select(ScrapeTask).where(
                ScrapeTask.status.in_(["queued", "running"])))}
            out = []
            for k in keywords:
                if k in active:
                    continue
                t = ScrapeTask(keyword=k, created_at=datetime.now(), company_id=company_id, priority=priority)
                s.add(t)
                out.append(t)
                active.add(k)
            s.commit()
            for t in out:
                s.refresh(t)
            return out

    def tasks(self, statuses: Optional[list[str]] = None) -> list[ScrapeTask]:
        with self.session() as s:
            q = select(ScrapeTask)
            if statuses:
                q = q.where(ScrapeTask.status.in_(statuses))
            return list(s.exec(q.order_by(ScrapeTask.id)))

    def next_task(self, exclude: Optional[set] = None) -> Optional[ScrapeTask]:
        """优先级高的先执行，同优先级按入队顺序。"""
        t = [x for x in self.tasks(["queued"]) if not exclude or x.id not in exclude]
        return sorted(t, key=lambda x: (-(x.priority or 0), x.id))[0] if t else None

    # ── 笔记 ─────────────────────────────────────────────────
    def add_note(self, n: Note) -> Note:
        with self.session() as s:
            n.created_at = n.updated_at = datetime.now()
            s.add(n)
            s.commit()
            s.refresh(n)
            return n

    def get_note(self, nid: int) -> Optional[Note]:
        with self.session() as s:
            return s.get(Note, nid)

    def update_note(self, nid: int, **fields) -> Optional[Note]:
        with self.session() as s:
            n = s.get(Note, nid)
            if n:
                for k, v in fields.items():
                    setattr(n, k, v)
                n.updated_at = datetime.now()
                s.add(n)
                s.commit()
                s.refresh(n)
            return n

    def delete_note(self, nid: int) -> bool:
        with self.session() as s:
            n = s.get(Note, nid)
            if not n:
                return False
            s.delete(n)
            s.commit()
            return True

    def notes(self, post_id: Optional[str] = None) -> list[Note]:
        with self.session() as s:
            q = select(Note)
            if post_id:
                q = q.where(Note.post_id == post_id)
            return list(s.exec(q.order_by(Note.created_at)))

    # ── 用户关注的公司 ───────────────────────────────────────
    def save_company(self, c: Company) -> Company:
        with self.session() as s:
            s.merge(c)
            s.commit()
        return self.get_company(c.id)

    def get_company(self, cid: str) -> Optional[Company]:
        with self.session() as s:
            return s.get(Company, cid)

    def user_companies(self, include_removed: bool = False) -> list[Company]:
        with self.session() as s:
            q = select(Company)
            if not include_removed:
                q = q.where(Company.removed == False)  # noqa: E712
            return list(s.exec(q.order_by(Company.created_at)))

    def company_post_ids(self, cid: str, statuses: Optional[list[str]] = None) -> set[str]:
        """事件归一到该公司的帖子；statuses 限定帖子状态（默认已入库）。"""
        statuses = statuses or [PostStatus.INDEXED]
        with self.session() as s:
            ids = {e.post_id for e in s.exec(select(Event).where(Event.company_id == cid))}
            return {p.post_id for p in s.exec(select(Post).where(Post.post_id.in_(ids), Post.status.in_(statuses)))} if ids else set()

    def update_task(self, task_id: int, **fields) -> Optional[ScrapeTask]:
        with self.session() as s:
            t = s.get(ScrapeTask, task_id)
            if t:
                for k, v in fields.items():
                    setattr(t, k, v)
                s.add(t)
                s.commit()
                s.refresh(t)
            return t

    def delete_tasks(self, statuses: list[str]) -> int:
        with self.session() as s:
            rows = list(s.exec(select(ScrapeTask).where(ScrapeTask.status.in_(statuses))))
            for r in rows:
                s.delete(r)
            s.commit()
            return len(rows)

    # ── 预筛卡片决策 ─────────────────────────────────────────
    def record_cards(self, rows: list[CardDecision]) -> None:
        with self.session() as s:
            for r in rows:
                r.created_at = r.created_at or datetime.now()
                s.add(r)
            s.commit()

    def mark_card_clicked(self, post_id: str, keyword: str) -> None:
        with self.session() as s:
            row = s.exec(select(CardDecision).where(CardDecision.post_id == post_id, CardDecision.keyword == keyword)
                         .order_by(CardDecision.id.desc())).first()
            if row:
                row.clicked = True
                s.add(row)
                s.commit()

    def clicks_since(self, since: datetime, audit_only: bool = False) -> int:
        with self.session() as s:
            q = select(CardDecision).where(CardDecision.clicked == True, CardDecision.created_at >= since)  # noqa: E712
            if audit_only:
                q = q.where(CardDecision.audit == True)  # noqa: E712
            return len(list(s.exec(q)))

    def card_decisions(self, since: Optional[datetime] = None) -> list[CardDecision]:
        with self.session() as s:
            q = select(CardDecision)
            if since:
                q = q.where(CardDecision.created_at >= since)
            return list(s.exec(q.order_by(CardDecision.id)))

    def post_titles(self, statuses: Optional[list[str]] = None) -> list[tuple[str, str]]:
        with self.session() as s:
            q = select(Post)
            if statuses:
                q = q.where(Post.status.in_(statuses))
            return [(p.title, p.status) for p in s.exec(q) if p.title]

    def get_setting(self, key: str, default: dict) -> dict:
        with self.session() as s:
            row = s.get(AppSetting, key)
        return {**default, **json.loads(row.value)} if row else dict(default)

    def set_setting(self, key: str, value: dict) -> None:
        with self.session() as s:
            s.merge(AppSetting(key=key, value=json.dumps(value, ensure_ascii=False)))
            s.commit()

    # ── 读者从面经库删掉的帖子（只是不再展示，可恢复；帖子仍在库里，抓取时也不会重复抓） ──
    HIDDEN_KEY = "hidden_posts"

    def hidden_posts(self) -> dict[str, str]:
        return self.get_setting(self.HIDDEN_KEY, {"ids": {}})["ids"]

    def hide_post(self, post_id: str) -> None:
        ids = self.hidden_posts()
        ids.setdefault(post_id, datetime.now().strftime("%Y-%m-%d %H:%M"))
        self.set_setting(self.HIDDEN_KEY, {"ids": ids})

    def unhide_post(self, post_id: str) -> bool:
        ids = self.hidden_posts()
        if ids.pop(post_id, None) is None:
            return False
        self.set_setting(self.HIDDEN_KEY, {"ids": ids})
        return True

    # ── review ───────────────────────────────────────────────
    def add_review(self, post_id: str, reason: str, payload: dict) -> None:
        with self.session() as s:
            s.add(ReviewItem(post_id=post_id, reason=reason, created_at=datetime.now(),
                             payload=json.dumps(payload, ensure_ascii=False, default=str)))
            s.commit()

    def review_items(self) -> list[ReviewItem]:
        with self.session() as s:
            return list(s.exec(select(ReviewItem)))

    # ── rebuild ──────────────────────────────────────────────
    def rollback_status(self, from_status: str) -> int:
        """把 from_status 之后（含）的帖子回退到 from_status 的上一个状态，用于 prompt 升级重跑。"""
        order = PostStatus.ORDER
        idx = order.index(from_status)
        target = order[idx - 1]
        later = set(order[idx:]) | {PostStatus.REVIEW}
        if from_status == PostStatus.CHUNKED:
            later |= {PostStatus.ARCHIVED}
        n = 0
        for p in self.all_posts():
            if p.status in later:
                if p.status == PostStatus.ARCHIVED and "重复" in (p.error or ""):
                    continue
                self.set_status(p.post_id, target)
                n += 1
        return n
