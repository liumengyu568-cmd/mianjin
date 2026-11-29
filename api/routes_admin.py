"""测试控制台接口（/admin 页面用）：发起抓取、查看抓取结果、抓取归库。

抓取和归库都是长任务，在后台线程里跑；同一时间只允许一个任务，前端轮询 /api/admin/job 看日志。
"""
from __future__ import annotations

import json
import logging
import threading
import time
import traceback
import uuid
from typing import Callable, Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.deps import get_deps, get_queue
from infra import settings

router = APIRouter(prefix="/admin")


# ── 后台任务 ──────────────────────────────────────────────────

class _LogHandler(logging.Handler):
    def __init__(self, sink: Callable[[str], None]):
        super().__init__(logging.INFO)
        self.sink = sink

    def emit(self, record):
        if record.name.split(".")[0] in ("agents", "skills", "infra"):
            self.sink(f"[{record.levelname.lower()}] {record.getMessage()}")


class Job:
    def __init__(self, kind: str):
        self.id = uuid.uuid4().hex[:8]
        self.kind = kind
        self.running = True
        self.logs: list[str] = []
        self.result: Optional[dict] = None
        self.error: Optional[str] = None
        self.started = time.time()
        self.ended: Optional[float] = None

    def log(self, msg: str) -> None:
        self.logs.append(f"{time.strftime('%H:%M:%S')} {msg}")
        del self.logs[:-500]

    def view(self, since: int = 0) -> dict:
        return {"id": self.id, "kind": self.kind, "running": self.running, "result": self.result,
                "error": self.error, "logs": self.logs[since:], "n_logs": len(self.logs),
                "elapsed": round((self.ended or time.time()) - self.started, 1)}


_job: Optional[Job] = None
_lock = threading.Lock()


def _start(kind: str, fn: Callable[[Job], dict]) -> Job:
    global _job
    with _lock:
        if _job and _job.running:
            raise HTTPException(409, f"已有任务在运行：{_job.kind}")
        job = _job = Job(kind)

    def worker():
        h = _LogHandler(job.log)
        logging.getLogger().addHandler(h)
        try:
            job.result = fn(job)
            job.log("✓ 完成")
        except Exception as e:  # noqa: BLE001
            job.error = f"{type(e).__name__}: {e}"
            job.log("✗ 失败：" + job.error)
            job.log(traceback.format_exc(limit=3))
        finally:
            logging.getLogger().removeHandler(h)
            job.running = False
            job.ended = time.time()

    threading.Thread(target=worker, daemon=True).start()
    return job


@router.get("/job")
def job(since: int = 0):
    return _job.view(since) if _job else None


# ── 配置与统计 ────────────────────────────────────────────────

@router.get("/config")
def config():
    d = get_deps()
    pol = d.policies
    runs = d.store.keyword_runs()
    ai = {k["keyword"]: k for k in d.store.get_setting(AI_KW_KEY, {"items": []})["items"]}
    kws = settings.keywords() + [k for k in runs if k not in settings.keywords()]
    kws = list(dict.fromkeys(kws + [t.keyword for t in d.store.tasks()] + list(ai)))
    active = {t.keyword for t in d.store.tasks(["queued", "running"])}
    yields = {y["keyword"]: y for y in _yields(d)}
    keywords = [{"keyword": k, "scraped": k in runs, "queued": k in active,
                 "last_run": runs[k].last_run.strftime("%m-%d %H:%M") if k in runs and runs[k].last_run else None,
                 "found": runs[k].found if k in runs else 0, "new": runs[k].new if k in runs else 0,
                 "ai": k in ai, "ai_reason": ai[k]["reason"] if k in ai else None,
                 "rate": yields.get(k, {}).get("rate"), "low": yields.get(k, {}).get("low", False)}
                for k in kws]
    return {"keywords": keywords, "per_run_limit": pol.scrape.per_run_limit,
            "per_keyword": pol.scrape.per_keyword, "delay_seconds": list(pol.scrape.delay_seconds),
            "llm_configured": d.llm is not None, "status": d.store.status_counts(),
            "profile_dir": str(__import__("infra.browser", fromlist=["USER_DATA_DIR"]).USER_DATA_DIR)}


# ── 预筛统计与搜索词运营 ──────────────────────────────────────

AI_KW_KEY = "ai_keywords"


def _post_status(d) -> dict[str, tuple[str, str]]:
    return {p.post_id: (p.status, p.error or "") for p in d.store.all_posts()}


def _yields(d) -> list[dict]:
    from skills.scrape_keywords import keyword_yield
    return keyword_yield(d.store.card_decisions(), _post_status(d))


@router.get("/prefilter")
def prefilter_stats(days: int = 30):
    from datetime import datetime, timedelta

    from skills.scrape_keywords import keyword_yield, prefilter_quality
    d = get_deps()
    cards = d.store.card_decisions(datetime.now() - timedelta(days=days))
    ps = _post_status(d)
    q = get_queue()
    return {"quality": prefilter_quality(cards, ps), "yields": keyword_yield(cards, ps),
            "clicks_today": q.clicks_today(), "daily_cap": d.policies.scrape.daily_cap,
            "llm": d.llm is not None, "enabled": d.policies.prefilter.enabled}


class SuggestReq(BaseModel):
    n: int = 10


@router.post("/keywords/suggest")
def suggest(req: SuggestReq):
    """让 DeepSeek 按覆盖缺口和各词有效率提出新搜索词，加入关键词池（标「AI」）。"""
    from collections import Counter
    from datetime import datetime

    from skills.scrape_keywords import suggest_keywords
    d = get_deps()
    if d.llm is None:
        raise HTTPException(400, "未配置 LLM_API_KEY")
    cov: Counter = Counter()
    for e in d.store.all_events():
        p = d.store.get_post(e.post_id)
        if p and p.status == "indexed":
            cov[d.normalizer.company_name(e.company_id) or e.company_raw or "未知"] += 1
    for c in d.normalizer.companies.values():
        cov.setdefault(c.get("name"), 0)
    cfg = config()
    existing = [k["keyword"] for k in cfg["keywords"]]
    items = suggest_keywords(d.llm, settings.prompt("keywords_v1.md"), dict(cov), _yields(d), existing, req.n)
    store = d.store.get_setting(AI_KW_KEY, {"items": []})
    now = datetime.now().strftime("%m-%d %H:%M")
    store["items"] += [{**it, "created": now} for it in items]
    d.store.set_setting(AI_KW_KEY, store)
    return {"added": items}


class KeywordReq(BaseModel):
    keyword: str


@router.post("/keywords/dismiss")
def dismiss(req: KeywordReq):
    d = get_deps()
    store = d.store.get_setting(AI_KW_KEY, {"items": []})
    store["items"] = [i for i in store["items"] if i["keyword"] != req.keyword]
    d.store.set_setting(AI_KW_KEY, store)
    return {"ok": True}


# ── 抓取队列 ──────────────────────────────────────────────────

class EnqueueReq(BaseModel):
    keywords: list[str]


class QueueSettingsReq(BaseModel):
    round_limit: Optional[int] = None
    per_keyword: Optional[int] = None
    interval_minutes: Optional[int] = None
    auto_build: Optional[bool] = None
    build_mode: Optional[Literal["auto", "llm", "rule"]] = None
    headless: Optional[bool] = None
    ocr: Optional[bool] = None


@router.get("/queue")
def queue_state(since: int = 0):
    return get_queue().snapshot(since)


@router.post("/queue/enqueue")
def queue_enqueue(req: EnqueueReq):
    n = get_queue().enqueue(req.keywords)
    return {"added": n, **get_queue().snapshot(10 ** 9)}


@router.post("/queue/settings")
def queue_settings(req: QueueSettingsReq):
    return get_queue().update_settings(**req.model_dump())


@router.post("/queue/{action}")
def queue_action(action: Literal["pause", "resume", "run-now", "clear", "clear-cooldown"]):
    q = get_queue()
    if action == "pause":
        q.pause()
    elif action == "resume":
        q.resume()
    elif action == "run-now":
        q.run_now()
    elif action == "clear-cooldown":
        q.clear_cooldown()
    else:
        n = q.store.delete_tasks(["done", "cancelled", "failed"])
        q.log(f"清理了 {n} 条已结束的任务")
    return q.snapshot(10 ** 9)


@router.post("/queue/tasks/{task_id}/{action}")
def task_action(task_id: int, action: Literal["cancel", "retry"]):
    q = get_queue()
    (q.cancel if action == "cancel" else q.retry)(task_id)
    return q.snapshot(10 ** 9)


# ── 抓取归库 ──────────────────────────────────────────────────

class BuildReq(BaseModel):
    mode: Literal["llm", "rule"] = "llm"
    limit: Optional[int] = None
    rebuild_from: Optional[str] = None


def run_build(mode: str, log: Callable[[str], None], limit: Optional[int] = None,
              rebuild_from: Optional[str] = None) -> dict:
    """归库主体（不加锁；调用方负责 pipeline_lock）。mode=auto：有 LLM key 用 LLM，否则纯规则。"""
    from agents import ingest_pipeline
    from infra.ocr import ocr_image
    d = get_deps()
    if mode == "auto":
        mode = "llm" if d.llm is not None else "rule"
    if rebuild_from:
        log(f"回退 {d.store.rollback_status(rebuild_from)} 篇帖子到 {rebuild_from} 之前")
    ctx = ingest_pipeline.Ctx(store=d.store, policies=d.policies, normalizer=d.normalizer, llm=d.llm,
                              emb=d.emb, vector=d.vector, ocr_fn=ocr_image, chunk_mode=mode,
                              system_prompt=settings.prompt("chunker_v1.md"))
    log(f"开始归库（{'LLM 切块' if mode == 'llm' else '纯规则切块'}）")
    r = ingest_pipeline.run(ctx, limit, on_progress=log)
    r["status"] = d.store.status_counts()
    r["chunk_tokens"] = d.store.chunk_token_stats(ctx.version)
    return r


@router.post("/build")
def start_build(req: BuildReq):
    from agents.scrape_queue import pipeline_lock
    d0 = get_deps()
    if req.mode == "llm" and d0.llm is None:
        raise HTTPException(400, "未配置 LLM_API_KEY，请改用「纯规则」模式或先在 .env 里填 key")
    if pipeline_lock.locked():
        raise HTTPException(409, "抓取队列正在跑一轮（含自动归库），请稍后再试")

    def fn(job: Job) -> dict:
        with pipeline_lock:
            return run_build(req.mode, job.log, req.limit, req.rebuild_from)

    return _start("build", fn).view()


# ── 查看抓取结果 ──────────────────────────────────────────────

@router.get("/posts")
def posts(status: Optional[str] = None, q: Optional[str] = None):
    d = get_deps()
    out = []
    for p in d.store.all_posts():
        if status and p.status != status:
            continue
        if q and q not in p.title and q not in p.body and q not in p.keyword:
            continue
        imgs = d.store.get_images(p.post_id)
        out.append({"post_id": p.post_id, "title": p.title, "url": p.url, "keyword": p.keyword,
                    "status": p.status, "error": p.error,
                    "publish_time": p.publish_time.strftime("%Y-%m-%d") if p.publish_time else None,
                    "crawl_time": p.crawl_time.strftime("%m-%d %H:%M") if p.crawl_time else None,
                    "n_images": len(imgs), "likes": p.like_count, "collects": p.collect_count,
                    "n_events": len(d.store.get_events(p.post_id))})
    out.sort(key=lambda x: x["crawl_time"] or "", reverse=True)
    return out


@router.get("/posts/{post_id}")
def post_detail(post_id: str):
    d = get_deps()
    p = d.store.get_post(post_id)
    if not p:
        raise HTTPException(404, "post not found")
    imgs = d.store.get_images(post_id)
    ocr = d.store.get_ocr_lines(post_id)
    doc = d.store.get_canonical(post_id)
    return {"post_id": p.post_id, "url": p.url, "title": p.title, "body": p.body, "tags": json.loads(p.tags or "[]"),
            "keyword": p.keyword, "status": p.status, "error": p.error,
            "publish_time": str(p.publish_time) if p.publish_time else None,
            "likes": p.like_count, "collects": p.collect_count, "comments": p.comment_count,
            "images": [{"idx": i.idx, "url": f"/api/image/{post_id}/{i.idx}", "skipped": i.skipped,
                        "w": i.width, "h": i.height} for i in imgs],
            "ocr": [{"img_idx": l.img_idx, "line_no": l.line_no, "text": l.text, "conf": round(l.conf, 2)} for l in ocr],
            "canonical": [{"line": r.line, "src": r.src, "img_idx": r.img_idx, "text": doc.lines[r.line]}
                          for r in doc.line_map] if doc else None,
            "n_events": len(d.store.get_events(post_id)),
            "n_questions": len(d.store.get_questions(post_id=post_id))}


class ApproveReq(BaseModel):
    post_ids: list[str]
    mode: Literal["llm", "rule"] = "llm"


@router.post("/approve")
def approve(req: ApproveReq):
    """人工通过「待人工」的帖子（跳过校验规则，直接入库）。"""
    from agents import ingest_pipeline
    from agents.scrape_queue import pipeline_lock
    if pipeline_lock.locked():
        raise HTTPException(409, "抓取队列正在跑一轮，请稍后再试")

    def fn(job: Job) -> dict:
        d = get_deps()
        ctx = ingest_pipeline.Ctx(store=d.store, policies=d.policies, normalizer=d.normalizer, llm=d.llm,
                                  emb=d.emb, vector=d.vector, chunk_mode=req.mode)
        with pipeline_lock:
            r = ingest_pipeline.approve_review(ctx, req.post_ids, job.log)
        r["status"] = d.store.status_counts()
        return r

    return _start("build", fn).view()
