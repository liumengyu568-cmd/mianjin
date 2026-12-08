"""① 添加关注公司：识别 → 用户确认 → 插队烤 5 篇 → 先上架 → 每天补烤（至多 7 天）。

单用户 MVP：不区分用户，关注的公司就是面经库的一页。
状态：baking 烤制中 / waiting 今天烤完了，明天补烤 / ready 已凑够 / partial 只找到几篇 / empty 没找到。
"""
from __future__ import annotations

import hashlib
import json
import logging
import random
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

from domain.models import Company
from infra import settings
from infra.company_identity import canonical_company_id
from skills.core_company_identify import bake_keywords, clean_name, identify

log = logging.getLogger(__name__)

BAKE_PRIORITY = 10
TOP_UP_DAYS = 7
ART_POOL = settings.CONFIG_DIR / "art_pool.json"


def load_art_pool(path: Path = ART_POOL) -> list[dict]:
    """图标池支持独立 PNG 配对（id/images），兼容旧版 image/artCrops。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def art_key(art: dict) -> str:
    return art.get("id") or art.get("image") or ""


def pick_art(pool: list[dict], used: list[str]) -> dict:
    """在使用次数最少的组合中随机选一对；空池保留前端兜底。"""
    if not pool:
        return {}
    count = Counter(used)
    least = min(count[art_key(a)] for a in pool)
    return dict(random.choice([a for a in pool if count[art_key(a)] == least]))


def backfill_art(store, pool: list[dict]) -> int:
    """仅补齐无图标公司的 art，不改变关注、帖子或抓取任务；可重复运行。"""
    companies = store.user_companies(include_removed=True)
    used = [art_key(json.loads(c.art or "{}")) for c in companies]
    updated = 0
    for c in companies:
        if json.loads(c.art or "{}"):
            continue
        art = pick_art(pool, used)
        if art:
            c.art = json.dumps(art, ensure_ascii=False)
            store.save_company(c)
            used.append(art_key(art))
            updated += 1
    return updated


def company_id_for(name: str) -> str:
    return "u-" + hashlib.md5(name.strip().lower().encode()).hexdigest()[:8]


class FollowService:
    def __init__(self, store, normalizer, llm, queue=None, builtin: Optional[list[dict]] = None,
                 art_pool: Optional[list[dict]] = None):
        self.store = store
        self.normalizer = normalizer
        self.llm = llm
        self.queue = queue
        self.builtin = builtin or []           # 前端目录里的内置公司 [{id, name, aliases}]
        self.art_pool = load_art_pool() if art_pool is None else art_pool
        backfill_art(store, self.art_pool)
        self._checked_on: Optional[str] = None
        for c in store.user_companies():
            normalizer.add_company(c.id, c.name, json.loads(c.aliases))

    # ── 识别 ─────────────────────────────────────────────────
    def find_existing(self, name: str) -> Optional[dict]:
        key = clean_name(name).lower().replace(" ", "")
        for c in self.builtin:
            if key in {n.lower().replace(" ", "") for n in [c["name"], *c.get("aliases", [])]}:
                return {"id": c["id"], "name": c["name"], "custom": False}
        for c in self.store.user_companies():
            if key in {n.lower().replace(" ", "") for n in [c.name, *json.loads(c.aliases)]}:
                return {"id": c.id, "name": c.name, "custom": True}
        cid = self.normalizer.normalize_company(clean_name(name))
        if cid:
            hit = next((c for c in self.builtin if c["id"] == cid), None)
            if hit:
                return {"id": hit["id"], "name": hit["name"], "custom": False}
            uc = self.store.get_company(cid)
            if uc and not uc.removed:
                return {"id": uc.id, "name": uc.name, "custom": True}
        return None

    def identify(self, name: str) -> dict:
        name = clean_name(name)
        if not name:
            return {"status": "invalid", "message": "请输入公司名称"}
        existing = self.find_existing(name)
        if existing:
            return {"status": "exists", "company": existing}
        out = identify(name, self.llm, settings.prompt("company_identify_v1.md"))
        # 识别出的标准名可能其实已经收录（如输入「月之暗面科技」→ 月之暗面）
        for cand in out.candidates:
            existing = self.find_existing(cand.name)
            if existing:
                return {"status": "exists", "company": existing}
        return {"status": "confirm", "input": name, "is_company": out.is_company,
                "candidates": [c.model_dump() for c in out.candidates]}

    # ── 关注 / 取消 ──────────────────────────────────────────
    def follow(self, name: str, aliases: list[str]) -> dict:
        name = clean_name(name)
        if not name:
            raise ValueError("公司名称不能为空")
        existing = self.find_existing(name)
        if existing and existing["custom"] is False:
            return {"status": "exists", "company": existing}
        cid = existing["id"] if existing else company_id_for(name)
        aliases = [a for a in dict.fromkeys(clean_name(a) for a in aliases) if a and a != name][:5]
        old = self.store.get_company(cid)
        used = [art_key(json.loads(c.art or "{}")) for c in self.store.user_companies(include_removed=True) if c.id != cid]
        art = json.loads(old.art) if old and old.art not in ("", "{}") else pick_art(self.art_pool, used)
        c = self.store.save_company(Company(
            id=cid, name=name, aliases=json.dumps(aliases, ensure_ascii=False), art=json.dumps(art, ensure_ascii=False),
            removed=False, created_at=old.created_at if old else datetime.now(),
            note=old.note if old else "", last_bake_date=None))
        self.normalizer.add_company(cid, name, aliases)
        self._enqueue(c)
        return {"status": "baking", "company": self.status(cid)}

    def unfollow(self, cid: str) -> None:
        c = self.store.get_company(cid)
        if not c:
            raise KeyError(cid)
        c.removed = True
        self.store.save_company(c)
        for t in self.store.tasks(["queued"]):
            if t.company_id == cid:
                self.store.update_task(t.id, status="cancelled", note="已取消关注", finished_at=datetime.now())

    def _enqueue(self, c: Company) -> int:
        added = self.store.enqueue(bake_keywords(c.name, json.loads(c.aliases)), company_id=c.id,
                                   priority=BAKE_PRIORITY)
        c.last_bake_date = date.today().isoformat()
        self.store.save_company(c)
        if self.queue:
            self.queue.log(f"🍞 关注公司「{c.name}」：入队 {len(added)} 个搜索词（插队）")
            self.queue.run_now()
        return len(added)

    # ── 进度与状态 ───────────────────────────────────────────
    def progress(self, cid: str) -> tuple[int, int]:
        c = self.store.get_company(cid)
        ids = self.store.company_post_ids(cid)
        if c:
            canonical = canonical_company_id(c.name, json.loads(c.aliases))
            if canonical and canonical != cid:
                ids |= self.store.company_post_ids(canonical)
        ids -= set(self.store.hidden_posts())
        return len(ids), (c.target if c else 5)

    def status(self, cid: str) -> dict:
        c = self.store.get_company(cid)
        done, target = self.progress(cid)
        mine = [t for t in self.store.tasks(["queued", "running"]) if t.company_id == cid]
        age = (datetime.now() - c.created_at).days if c.created_at else 0
        if done >= target:
            st = "ready"
        elif mine:
            st = "baking"
        elif age < TOP_UP_DAYS:
            st = "waiting"
        else:
            st = "partial" if done else "empty"
        ahead = 0
        if mine and not any(t.status == "running" for t in mine):
            first = min(mine, key=lambda t: t.id)
            ahead = len({t.company_id or t.keyword for t in self.store.tasks(["queued", "running"])
                         if (t.priority or 0) >= (first.priority or 0) and t.id < first.id and t.company_id != cid})
        q = self.queue.snapshot(10 ** 9) if self.queue else {}
        return {"id": c.id, "name": c.name, "aliases": json.loads(c.aliases), "status": st, "done": done,
                "target": target, "ahead": ahead, "running": any(t.status == "running" for t in mine),
                "queueState": q.get("state"), "queueResumeAt": q.get("next_round_at") or q.get("cooldown_until"),
                "art": json.loads(c.art or "{}"), "createdAt": c.created_at.strftime("%Y-%m-%d") if c.created_at else None}

    def statuses(self) -> list[dict]:
        return [self.status(c.id) for c in self.store.user_companies()]

    def daily_top_up(self, today: Optional[date] = None) -> int:
        """每天一次：没凑够、没在烤、关注不满 7 天的公司重新入队。返回入队的公司数。"""
        today = today or date.today()
        if self._checked_on == today.isoformat():
            return 0
        self._checked_on = today.isoformat()
        n = 0
        for c in self.store.user_companies():
            done, target = self.progress(c.id)
            active = any(t.company_id == c.id for t in self.store.tasks(["queued", "running"]))
            fresh = c.created_at and (datetime.combine(today, datetime.min.time()) - c.created_at) < timedelta(days=TOP_UP_DAYS)
            if done < target and not active and fresh and c.last_bake_date != today.isoformat():
                self._enqueue(c)
                n += 1
        return n
