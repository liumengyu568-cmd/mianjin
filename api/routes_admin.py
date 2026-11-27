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

from api.deps import get_deps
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
    kws = settings.keywords() + [k for k in runs if k not in settings.keywords()]
    keywords = [{"keyword": k, "scraped": k in runs,
                 "last_run": runs[k].last_run.strftime("%m-%d %H:%M") if k in runs and runs[k].last_run else None,
                 "found": runs[k].found if k in runs else 0, "new": runs[k].new if k in runs else 0}
                for k in kws]
    return {"keywords": keywords, "per_run_limit": pol.scrape.per_run_limit,
            "per_keyword": pol.scrape.per_keyword, "delay_seconds": list(pol.scrape.delay_seconds),
            "llm_configured": d.llm is not None, "status": d.store.status_counts(),
            "profile_dir": str(__import__("infra.browser", fromlist=["USER_DATA_DIR"]).USER_DATA_DIR)}


# ── 发起抓取 ──────────────────────────────────────────────────

class ScrapeReq(BaseModel):
    keywords: list[str]
    limit: int = 20
    per_keyword: int = 20
    headless: bool = False
    ocr: bool = True


@router.post("/scrape")
def start_scrape(req: ScrapeReq):
    kws = [k.strip() for k in req.keywords if k.strip()]
    if not kws:
        raise HTTPException(400, "至少填一个关键词")

    def fn(job: Job) -> dict:
        from agents import ingest_pipeline
        d = get_deps()
        pol = d.policies
        job.log(f"开始抓取：{len(kws)} 个关键词，上限 {req.limit} 篇，每词 {req.per_keyword} 条，"
                f"{'后台' if req.headless else '显示浏览器'}")
        r = ingest_pipeline.scrape(d.store, kws, req.limit, req.per_keyword, headless=req.headless,
                                   delay=tuple(pol.scrape.delay_seconds), on_progress=job.log)
        job.log(f"抓取结束：新增 {r['new']}，已存在跳过 {r['skipped']}，失败 {r['failed']}")
        if req.ocr and r["new"]:
            from infra.ocr import ocr_image
            job.log("开始本地 OCR（首次会加载 PaddleOCR 模型）…")
            ctx = ingest_pipeline.Ctx(store=d.store, policies=pol, normalizer=d.normalizer, ocr_fn=ocr_image)
            r["ocr"] = ingest_pipeline.run(ctx, stages=["ocr"], on_progress=job.log)["stages"]["ocr"]
        r["status"] = d.store.status_counts()
        return r

    return _start("scrape", fn).view()


# ── 抓取归库 ──────────────────────────────────────────────────

class BuildReq(BaseModel):
    mode: Literal["llm", "rule"] = "llm"
    limit: Optional[int] = None
    rebuild_from: Optional[str] = None


@router.post("/build")
def start_build(req: BuildReq):
    d0 = get_deps()
    if req.mode == "llm" and d0.llm is None:
        raise HTTPException(400, "未配置 LLM_API_KEY，请改用「纯规则」模式或先在 .env 里填 key")

    def fn(job: Job) -> dict:
        from agents import ingest_pipeline
        from infra.ocr import ocr_image
        d = get_deps()
        if req.rebuild_from:
            job.log(f"回退 {d.store.rollback_status(req.rebuild_from)} 篇帖子到 {req.rebuild_from} 之前")
        ctx = ingest_pipeline.Ctx(store=d.store, policies=d.policies, normalizer=d.normalizer, llm=d.llm,
                                  emb=d.emb, vector=d.vector, ocr_fn=ocr_image, chunk_mode=req.mode,
                                  system_prompt=settings.prompt("chunker_v1.md"))
        job.log(f"开始归库（{'LLM 切块' if req.mode == 'llm' else '纯规则切块'}）")
        r = ingest_pipeline.run(ctx, req.limit, on_progress=job.log)
        r["status"] = d.store.status_counts()
        r["chunk_tokens"] = d.store.chunk_token_stats(ctx.version)
        return r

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
