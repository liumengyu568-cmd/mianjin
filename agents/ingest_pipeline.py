"""①②③ 入库流水线（§6.7）。

scraped → ocr_done → canonical → chunked → validated → consolidated → indexed
每个阶段只处理 status = 上一状态 的帖子，处理完写入新状态，可随时中断、重跑。
"""
from __future__ import annotations

import json
import logging
import random
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from domain.models import Image, PostStatus
from domain.policies import Policies
from domain.schemas import ChunkResult
from infra import settings
from infra.tracer import tracer
from skills import (core_chunker, core_consolidator, core_indexer, core_prechunk, core_validator,
                    memory_canonical)
from skills.core_normalizer import Normalizer

log = logging.getLogger(__name__)


@dataclass
class Ctx:
    store: object
    policies: Policies
    normalizer: Normalizer
    llm: Optional[object] = None
    emb: Optional[object] = None
    vector: Optional[object] = None
    ocr_fn: Optional[Callable] = None
    chunk_mode: str = "llm"             # llm | rule（无 API key 时可用纯规则基线）
    system_prompt: str = ""

    @property
    def version(self) -> str:
        return self.policies.pipeline_version if self.chunk_mode == "llm" else "rule-v1"


@dataclass
class Stage:
    name: str
    input_status: str
    output_status: str
    run: Callable          # (ctx, post) -> Optional[str]：返回非 None 时作为覆盖的输出状态


# ── 各阶段 ───────────────────────────────────────────────────

def _ocr(ctx: Ctx, post) -> None:
    from infra.ocr import is_content_image
    lines = []
    for im in ctx.store.get_images(post.post_id):
        p = Path(im.path)
        if not p.exists():
            continue
        ok, w, h = is_content_image(p, ctx.policies.ocr)
        im.width, im.height, im.skipped = w, h, not ok
        if ok and ctx.ocr_fn:
            lines += ctx.ocr_fn(p, im.idx)
        ctx.store.save_images(post.post_id, [im])
    ctx.store.save_ocr_lines(post.post_id, lines)


def _canonical(ctx: Ctx, post) -> Optional[str]:
    tags = json.loads(post.tags or "[]")
    doc = memory_canonical.build_canonical(post.post_id, post.title, post.body,
                                           ctx.store.get_ocr_lines(post.post_id), tags)
    sh = memory_canonical.compute_simhash("\n".join(doc.lines[1:]) or doc.text)
    others = [(pid, s) for pid, s in ctx.store.simhashes() if pid != post.post_id]
    dup = memory_canonical.find_duplicate(sh, others, ctx.policies.dedup.simhash_distance)
    with ctx.store.session() as s:
        p = s.get(type(post), post.post_id)
        p.simhash = sh
        s.add(p)
        s.commit()
    ctx.store.save_canonical(doc)
    if dup:
        ctx.store.set_status(post.post_id, PostStatus.ARCHIVED, error=f"重复：{dup}")
        return PostStatus.ARCHIVED
    return None


def _run_chunker(ctx: Ctx, doc, errors=None) -> ChunkResult:
    if ctx.chunk_mode == "rule":
        return core_prechunk.rule_chunk(doc.lines, ctx.policies.prechunk_patterns)
    if ctx.llm is None:
        raise RuntimeError("未配置 LLM（.env 中 LLM_API_KEY）；可用 --rule 走纯规则切块")
    hints = core_prechunk.prechunk(doc.lines, ctx.policies.prechunk_patterns)
    res, usage = core_chunker.chunk(doc, hints, ctx.llm, ctx.system_prompt,
                                    ctx.policies.chunk.max_lines_per_call, errors, ctx.policies.chunk.retry)
    tracer.current.add_tokens(usage.prompt_tokens, usage.completion_tokens)
    ctx.store.save_chunk_cache(doc.post_id, ctx.version, res.model_dump_json(),
                               usage.prompt_tokens, usage.completion_tokens)
    return res


def _chunk(ctx: Ctx, post) -> Optional[str]:
    doc = ctx.store.get_canonical(post.post_id)
    cached = ctx.store.get_chunk_cache(post.post_id, ctx.version)
    if cached:
        res = ChunkResult.model_validate_json(cached.result_json)
    else:
        res = _run_chunker(ctx, doc)
        if ctx.chunk_mode == "rule":
            ctx.store.save_chunk_cache(post.post_id, ctx.version, res.model_dump_json(), 0, 0)
    if res.doc_type != "面试记录" or not res.events:
        ctx.store.set_status(post.post_id, PostStatus.ARCHIVED, ctx.version, error=f"非面试记录：{res.doc_type}")
        return PostStatus.ARCHIVED
    return None


def _validate(ctx: Ctx, post) -> Optional[str]:
    doc = ctx.store.get_canonical(post.post_id)
    res = ChunkResult.model_validate_json(ctx.store.get_chunk_cache(post.post_id, ctx.version).result_json)
    issues = core_validator.validate(doc, res, ctx.policies.chunk.min_coverage)
    if issues and ctx.chunk_mode == "llm" and ctx.llm is not None:
        for _ in range(ctx.policies.chunk.retry):
            res = _run_chunker(ctx, doc, errors=issues)
            issues = core_validator.validate(doc, res, ctx.policies.chunk.min_coverage)
            if not issues:
                break
    if issues:
        ctx.store.add_review(post.post_id, "校验失败", {"issues": [i.model_dump() for i in issues],
                                                        "result": res.model_dump()})
        ctx.store.set_status(post.post_id, PostStatus.REVIEW, ctx.version, error=issues[0].message)
        return PostStatus.REVIEW
    save_events(ctx, doc, res)
    return None


def save_events(ctx: Ctx, doc, res: ChunkResult) -> None:
    """按行号截取原文 → 归一公司/岗位/级别 → 写入情景层。"""
    events, questions = core_validator.materialize(doc, res)
    tags_text = " ".join(doc.tags)
    for e in events:
        e.company_id = ctx.normalizer.normalize_company(e.company_raw)
        e.role_id, lv = ctx.normalizer.normalize_role(e.role_raw)
        if e.level in (None, "未披露"):
            e.level = ctx.normalizer.normalize_level(e.level) or lv or \
                ctx.normalizer.normalize_level(doc.lines[0] + " " + tags_text) or "未披露"
    ctx.store.replace_events(doc.post_id, events, questions)


def approve_review(ctx: Ctx, post_ids: list[str], on_progress: Callable[[str], None] = lambda m: None) -> dict:
    """人工通过「待人工」帖子：跳过校验规则，直接用缓存的切块结果入库。
    行号越界的仍拒绝（无法按行截取原文），题目文本依旧由程序从规范原文逐字截取。"""
    ok, skipped = [], []
    for pid in post_ids:
        post = ctx.store.get_post(pid)
        cache = ctx.store.get_chunk_cache(pid, ctx.version)
        if not post or post.status != PostStatus.REVIEW or not cache:
            skipped.append((pid, "不在待人工状态或没有切块结果"))
            continue
        doc = ctx.store.get_canonical(pid)
        res = ChunkResult.model_validate_json(cache.result_json)
        bad = [i for i in core_validator.validate(doc, res, 0.0) if i.code == "bad_lines"]
        if bad:
            skipped.append((pid, bad[0].message))
            continue
        save_events(ctx, doc, res)
        ctx.store.set_status(pid, PostStatus.VALIDATED, ctx.version, error=f"人工通过（原因：{post.error[:80]}）")
        ok.append(pid)
        on_progress(f"✓ 人工通过 {pid} {post.title[:24]}")
    for pid, why in skipped:
        on_progress(f"✗ 跳过 {pid}：{why}")
    r = run(ctx, stages=["consolidate", "index"], on_progress=on_progress) if ok else {}
    return {"approved": ok, "skipped": skipped, "stages": r.get("stages")}


def _consolidate(ctx: Ctx, post) -> None:
    qs = ctx.store.get_questions(post_id=post.post_id)
    core_consolidator.assign_clusters(qs, ctx.emb, ctx.store, ctx.policies.cluster.sim_threshold)
    for key in {(e.company_id, e.role_id) for e in ctx.store.get_events(post.post_id) if e.company_id and e.role_id}:
        core_consolidator.rebuild_profile(key[0], key[1], ctx.store)


def _index(ctx: Ctx, post) -> None:
    core_indexer.index_post(post.post_id, ctx.store, ctx.vector, ctx.emb,
                            (ctx.normalizer.company_name, ctx.normalizer.role_name))


STAGES = [
    Stage("ocr", PostStatus.SCRAPED, PostStatus.OCR_DONE, _ocr),
    Stage("canonical", PostStatus.OCR_DONE, PostStatus.CANONICAL, _canonical),
    Stage("chunk", PostStatus.CANONICAL, PostStatus.CHUNKED, _chunk),
    Stage("validate", PostStatus.CHUNKED, PostStatus.VALIDATED, _validate),
    Stage("consolidate", PostStatus.VALIDATED, PostStatus.CONSOLIDATED, _consolidate),
    Stage("index", PostStatus.CONSOLIDATED, PostStatus.INDEXED, _index),
]


def run(ctx: Ctx, limit: Optional[int] = None, stages: Optional[list[str]] = None,
        on_progress: Callable[[str], None] = lambda m: None) -> dict:
    stats: dict[str, dict[str, int]] = {}
    tracer.new("ingest")
    for stage in STAGES:
        if stages and stage.name not in stages:
            continue
        st = stats.setdefault(stage.name, {"ok": 0, "diverted": 0, "error": 0})
        todo = ctx.store.posts_in_status(stage.input_status, limit)
        if todo:
            on_progress(f"▶ 阶段 {stage.name}：{len(todo)} 篇")
        for post in todo:
            with tracer.span(stage.name, post_id=post.post_id):
                try:
                    out = stage.run(ctx, post)
                    if out is None:
                        ctx.store.set_status(post.post_id, stage.output_status, ctx.version)
                        st["ok"] += 1
                    else:
                        st["diverted"] += 1
                        on_progress(f"  {post.post_id} → {out}（{ctx.store.get_post(post.post_id).error[:60]}）")
                except Exception as e:
                    log.exception("阶段 %s 失败：%s", stage.name, post.post_id)
                    on_progress(f"  ✗ {post.post_id} {stage.name} 失败：{e}")
                    ctx.store.set_error(post.post_id, stage.name, e)
                    st["error"] += 1
    tracer.current.dump(settings.data_dir() / "traces" / "ingest.jsonl")
    return {"stages": stats, "tokens": tracer.current.tokens}


def default_ctx(chunk_mode: str = "llm", store=None, with_ocr: bool = True) -> Ctx:
    from infra.db import Store
    from infra.embedder import get_embedder
    from infra.llm import get_llm
    from infra.vector import ChromaVectorStore
    ocr_fn = None
    if with_ocr:
        from infra.ocr import ocr_image
        ocr_fn = ocr_image
    return Ctx(store=store or Store(), policies=settings.policies(),
               normalizer=Normalizer(settings.aliases(), settings.data_dir() / "unknown_aliases.log"),
               llm=get_llm() if chunk_mode == "llm" else None, emb=get_embedder(), vector=ChromaVectorStore(),
               ocr_fn=ocr_fn, chunk_mode=chunk_mode, system_prompt=settings.prompt("chunker_v1.md"))


# ── ① 抓取（单独入口，不在 STAGES 内）────────────────────────

@dataclass
class KeywordResult:
    keyword: str
    found: int = 0
    new: int = 0
    skipped: int = 0
    failed: int = 0
    complete: bool = True      # False = 因达到篇数上限中途停止


@contextmanager
def scrape_session(headless: bool = True, on_progress: Callable[[str], None] = print):
    """打开一次浏览器（持久化登录），供多个关键词复用。"""
    from infra.browser import open_page, wait_for_login
    with open_page(headless=headless) as page:
        page.goto("https://www.xiaohongshu.com/explore", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(3000)
        if not headless and page.query_selector(".login-container, .login-modal"):
            on_progress("请在弹出的浏览器里扫码登录小红书（最多等 3 分钟）…")
            wait_for_login(page)
        yield page


def scrape_keyword(page, store, kw: str, limit: int, per_keyword: int, delay: tuple[float, float] = (2, 5),
                   on_progress: Callable[[str], None] = print) -> KeywordResult:
    """单个关键词：搜索 → 逐篇抓详情 → 下载图片，最多新增 limit 篇。风控时抛 BlockedError。"""
    import time

    from infra.browser import BlockedError
    from skills.scrape_fetch import download_images, fetch_post
    from skills.scrape_search import search_posts

    r = KeywordResult(kw)
    hits = search_posts(page, kw, per_keyword)
    r.found = len(hits)
    on_progress(f"🔍 搜索「{kw}」得到 {len(hits)} 条")
    for hit in hits:
        if r.new >= limit:
            r.complete = False
            break
        if store.has_post(hit.post_id):
            r.skipped += 1
            continue
        try:
            raw = fetch_post(page, hit)
            store.insert_post(raw)
            imgs = download_images(raw, settings.images_dir())
            store.save_images(raw.post_id, [Image(post_id=raw.post_id, idx=i.idx, path=i.path, url=i.url)
                                            for i in imgs])
            r.new += 1
            on_progress(f"  [{r.new}] {raw.post_id} {raw.title[:30]}（{len(imgs)} 图）")
        except BlockedError:
            raise
        except Exception as e:
            r.failed += 1
            log.warning("抓取失败 %s: %s", hit.post_id, e)
        time.sleep(random.uniform(*delay))
    store.record_keyword_run(kw, r.found, r.new)
    on_progress(f"✓「{kw}」完成：新增 {r.new} 篇，已存在跳过 {r.skipped}")
    return r


def scrape(store, keywords: list[str], limit: int, per_keyword: int, headless: bool = True,
           delay: tuple[float, float] = (2, 5), on_progress: Callable[[str], None] = print) -> dict:
    """命令行入口：多个关键词共用一个浏览器，总共最多新增 limit 篇。"""
    from infra.browser import BlockedError
    new = skipped = failed = 0
    with scrape_session(headless, on_progress) as page:
        try:
            for kw in keywords:
                if new >= limit:
                    break
                r = scrape_keyword(page, store, kw, limit - new, per_keyword, delay, on_progress)
                new, skipped, failed = new + r.new, skipped + r.skipped, failed + r.failed
        except BlockedError as e:
            on_progress(f"⚠️ 触发风控（{e}），已停止。请加 --no-headless 手动处理验证码/登录后重跑。")
    return {"new": new, "skipped": skipped, "failed": failed}
