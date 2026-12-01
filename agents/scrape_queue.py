"""① 抓取队列：关键词入队，后台 worker 串行逐个执行 搜索 → 抓详情 →（本轮结束后）OCR → 自动归库。

- 每「轮」共用一个浏览器，最多新增 round_limit 篇；达到上限时当前关键词留在队列里，下一轮继续；
- 队列里还有任务时，间隔 interval_minutes 分钟后自动开下一轮（0 = 立即接着跑）；
- 遇到验证码 / 访问频繁 / 要求登录：当前任务放回队列，整个队列暂停，并进入冷却（默认 6 小时）；
- 每天最多点开 daily_cap 篇，只在 active_hours 时段内跑，轮间隔在设定值上下随机浮动；
- 每个关键词先做 DeepSeek 预筛，只点开值得点的卡片（见 skills/scrape_prefilter.py）。
"""
from __future__ import annotations

import logging
import random
import threading
import time
from datetime import datetime, timedelta
from typing import Callable, Optional

from agents import ingest_pipeline

log = logging.getLogger(__name__)

# 抓取轮与手动归库共用：同一时间只有一个流水线在写库
pipeline_lock = threading.Lock()

DEFAULTS = {"round_limit": 15, "per_keyword": 20, "interval_minutes": 75, "auto_build": True,
            "build_mode": "auto", "headless": False, "ocr": True, "paused": False, "pause_reason": "",
            "cooldown_until": ""}
SETTINGS_KEY = "scrape_queue"


class ScrapeQueue:
    def __init__(self, store, policies, build_fn: Optional[Callable[[str, Callable], dict]] = None,
                 ocr_fn: Optional[Callable] = None, session_fn=None, keyword_fn=None, llm=None,
                 sleep_fn: Callable[[float], None] = time.sleep):
        self.store = store
        self.follow = None                  # FollowService：关注公司的进度判断与每日补烤（由 api.deps 挂上）
        self.llm = llm                      # 预筛用的 DeepSeek（None 时只用规则，且收紧点击上限）
        self.sleep_fn = sleep_fn
        self.policies = policies
        self.build_fn = build_fn            # (mode, log) -> dict
        self.ocr_fn = ocr_fn
        self.session_fn = session_fn or ingest_pipeline.scrape_session
        self.keyword_fn = keyword_fn or ingest_pipeline.scrape_keyword
        self.state = "idle"                 # idle / running / waiting / paused
        self.current: Optional[str] = None
        self.next_round_at: Optional[datetime] = None
        self.last_round: Optional[dict] = None
        self.logs: list[str] = []
        self._wake = threading.Event()
        self._stop = False
        self._thread: Optional[threading.Thread] = None
        for t in store.tasks(["running"]):      # 上次异常退出时卡在 running 的任务放回队列
            store.update_task(t.id, status="queued", note="服务重启，重新排队")

    # ── 设置 ─────────────────────────────────────────────────
    @property
    def settings(self) -> dict:
        return self.store.get_setting(SETTINGS_KEY, DEFAULTS)

    def update_settings(self, **kw) -> dict:
        s = self.settings
        s.update({k: v for k, v in kw.items() if k in DEFAULTS and v is not None})
        self.store.set_setting(SETTINGS_KEY, s)
        self._wake.set()
        return s

    def log(self, msg: str) -> None:
        self.logs.append(f"{time.strftime('%m-%d %H:%M:%S')} {msg}")
        del self.logs[:-800]

    # ── 控制 ─────────────────────────────────────────────────
    def enqueue(self, keywords: list[str]) -> int:
        added = self.store.enqueue([k.strip() for k in keywords if k.strip()])
        if added:
            self.log(f"＋ 入队 {len(added)} 个关键词：{'、'.join(t.keyword for t in added)}")
        self._wake.set()
        return len(added)

    def pause(self, reason: str = "手动暂停") -> None:
        self.update_settings(paused=True, pause_reason=reason)
        self.log(f"⏸ 队列暂停：{reason}")

    def resume(self) -> None:
        self.update_settings(paused=False, pause_reason="")
        self.next_round_at = None
        self.log("▶ 队列继续")

    def clear_cooldown(self) -> None:
        self.update_settings(cooldown_until="")
        self.log("🧊 已手动解除冷却")

    def cooldown_until(self) -> Optional[datetime]:
        v = self.settings.get("cooldown_until")
        try:
            t = datetime.fromisoformat(v) if v else None
        except ValueError:
            return None
        return t if t and t > datetime.now() else None

    def clicks_today(self) -> int:
        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        return self.store.clicks_since(start)

    def gate(self, now: Optional[datetime] = None) -> tuple[Optional[str], Optional[datetime]]:
        """能不能开新一轮：返回 (不能的原因, 预计可以开始的时间)；可以开始时返回 (None, None)。"""
        now = now or datetime.now()
        cd = self.cooldown_until()
        if cd:
            return "cooldown", cd
        start, end = self.policies.scrape.active_hours
        if not (start <= now.hour < end):
            nxt = now.replace(hour=start, minute=0, second=0, microsecond=0)
            return "off_hours", nxt if nxt > now else nxt + timedelta(days=1)
        if self.clicks_today() >= self.policies.scrape.daily_cap:
            nxt = (now + timedelta(days=1)).replace(hour=start, minute=0, second=0, microsecond=0)
            return "daily_cap", nxt
        return None, None

    def run_now(self) -> None:
        self.next_round_at = None
        self._wake.set()

    def cancel(self, task_id: int) -> None:
        self.store.update_task(task_id, status="cancelled", finished_at=datetime.now())

    def retry(self, task_id: int) -> None:
        self.store.update_task(task_id, status="queued", note="手动重试", finished_at=None)
        self._wake.set()

    def snapshot(self, since: int = 0) -> dict:
        s = self.settings
        state = "paused" if s["paused"] else self.state
        cd = self.cooldown_until()
        sp = self.policies.scrape
        return {"settings": s, "state": state, "current": self.current,
                "cooldown_until": cd.strftime("%m-%d %H:%M") if cd else None,
                "clicks_today": self.clicks_today(), "daily_cap": sp.daily_cap,
                "active_hours": list(sp.active_hours),
                "next_round_at": self.next_round_at.strftime("%H:%M:%S") if self.next_round_at else None,
                "last_round": self.last_round, "logs": self.logs[since:], "n_logs": len(self.logs),
                "tasks": [{"id": t.id, "keyword": t.keyword, "status": t.status, "found": t.found, "new": t.new,
                           "rounds": t.rounds, "note": t.note,
                           "created_at": t.created_at.strftime("%m-%d %H:%M") if t.created_at else None,
                           "finished_at": t.finished_at.strftime("%m-%d %H:%M") if t.finished_at else None}
                          for t in self.store.tasks()]}

    # ── worker ───────────────────────────────────────────────
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="scrape-queue", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop = True
        self._wake.set()

    def _loop(self) -> None:
        while not self._stop:
            if self.follow:
                try:
                    self.follow.daily_top_up()
                except Exception:  # noqa: BLE001
                    log.exception("关注公司每日补烤检查失败")
            s = self.settings
            if s["paused"] or self.store.next_task() is None:
                self.state = "idle"
                self.next_round_at = None
                self._wait(5)
                continue
            reason, until = self.gate()
            if reason:
                self.state = reason
                self.next_round_at = until
                self._wait(min(60.0, max(1.0, (until - datetime.now()).total_seconds())))
                continue
            if self.next_round_at and datetime.now() < self.next_round_at:
                self.state = "waiting"
                self._wait(min(30.0, (self.next_round_at - datetime.now()).total_seconds()))
                continue
            try:
                self.run_round()
            except Exception as e:  # noqa: BLE001
                log.exception("抓取轮异常")
                self.pause(f"本轮异常：{type(e).__name__}: {e}")
            if self.store.next_task() and not self.settings["paused"]:
                mins = self.settings["interval_minutes"] * random.uniform(0.8, 1.25)   # 不固定间隔
                self.next_round_at = datetime.now() + timedelta(minutes=mins) if mins > 0 else None
                if mins > 0:
                    self.log(f"⏱ 队列还有任务，下一轮 {self.next_round_at:%H:%M} 开始（可点「立即开始下一轮」）")

    def _wait(self, seconds: float) -> None:
        self._wake.wait(max(seconds, 0.1))
        self._wake.clear()

    def run_round(self) -> dict:
        """执行一轮（同步，可单测）。"""
        from infra.browser import BlockedError
        s = self.settings
        sp = self.policies.scrape
        left_today = max(0, sp.daily_cap - self.clicks_today())
        budget = min(int(s["round_limit"]), left_today)
        summary = {"started": datetime.now().strftime("%H:%M:%S"), "keywords": [], "new": 0, "blocked": None}
        if budget <= 0:
            self.log("今天的点击额度已用完，明天再继续")
            return summary
        pf = ingest_pipeline.make_prefilter(self.store, self.policies, self.llm)
        self.state = "running"
        self.log(f"━━ 新一轮开始：本轮最多新增 {budget} 篇（今日已点开 {sp.daily_cap - left_today}/{sp.daily_cap}）"
                 + ("" if self.llm else "；未配置 DeepSeek，预筛只用规则") + " ━━")
        with pipeline_lock:
            try:
                with self.session_fn(bool(s["headless"]), self.log) as page:
                    held: set = set()
                    round_new: dict = {}
                    first = True
                    while budget > 0 and not self.settings["paused"]:
                        task = self.store.next_task(exclude=held)
                        if task is None:
                            break
                        limit = budget
                        if task.company_id and self.follow:
                            # 关注公司：凑够目标篇数就停；本轮已抓到的还没入库，按「目标 × 2 次点开」封顶
                            done, target = self.follow.progress(task.company_id)
                            if done >= target:
                                self.store.update_task(task.id, status="done", note=f"已凑够 {done} 篇",
                                                       finished_at=datetime.now())
                                continue
                            limit = min(budget, target * 2 - done - round_new.get(task.company_id, 0))
                            if limit <= 0:
                                held.add(task.id)
                                self.store.update_task(task.id, note="等本轮抓到的帖子入库后再判断")
                                continue
                        if not first:
                            lo, hi = sp.keyword_break
                            t = random.uniform(lo, hi)
                            self.log(f"☕ 换词前休息 {t:.0f} 秒")
                            self.sleep_fn(t)
                        first = False
                        self.current = task.keyword
                        self.store.update_task(task.id, status="running", rounds=task.rounds + 1,
                                               started_at=task.started_at or datetime.now())
                        try:
                            r = self.keyword_fn(page, self.store, task.keyword, limit, int(s["per_keyword"]),
                                                tuple(sp.delay_seconds), self.log, prefilter=pf,
                                                read_base=sp.read_base_seconds)
                        except BlockedError as e:
                            self.store.update_task(task.id, status="queued", note=f"触发风控：{e}")
                            summary["blocked"] = str(e)
                            until = datetime.now() + timedelta(hours=sp.captcha_cooldown_hours)
                            self.update_settings(cooldown_until=until.isoformat(timespec="minutes"))
                            self.pause(f"触发风控（{e}）：请在浏览器里完成验证或扫码登录后点「继续」；"
                                       f"为保护账号，{until:%m-%d %H:%M} 前不会开新一轮")
                            break
                        except Exception as e:  # noqa: BLE001
                            self.store.update_task(task.id, status="failed", note=f"{type(e).__name__}: {e}",
                                                   finished_at=datetime.now())
                            self.log(f"✗「{task.keyword}」失败：{e}")
                            continue
                        budget -= r.new
                        if task.company_id:
                            round_new[task.company_id] = round_new.get(task.company_id, 0) + r.new
                        summary["new"] += r.new
                        summary["keywords"].append(task.keyword)
                        if r.complete:
                            self.store.update_task(task.id, status="done", found=r.found, new=task.new + r.new,
                                                   note="", finished_at=datetime.now())
                        else:
                            self.store.update_task(task.id, status="queued", found=r.found, new=task.new + r.new,
                                                   note="达到本轮上限，下一轮继续")
            finally:
                self.current = None
            if summary["new"] and s["ocr"] and self.ocr_fn:
                self.log("🔤 本地 OCR …")
                ctx = ingest_pipeline.Ctx(store=self.store, policies=self.policies, normalizer=None, ocr_fn=self.ocr_fn)
                ingest_pipeline.run(ctx, stages=["ocr"], on_progress=self.log)
            if summary["new"] and s["auto_build"] and self.build_fn:
                self.log("📦 自动归库 …")
                try:
                    r = self.build_fn(s["build_mode"], self.log)
                    summary["build"] = r.get("status")
                except Exception as e:  # noqa: BLE001
                    self.log(f"✗ 自动归库失败：{e}")
        self.state = "idle"
        self.last_round = summary
        self.log(f"━━ 本轮结束：新增 {summary['new']} 篇 ━━")
        return summary
