"""① 抓取入口：python scripts/run_scrape.py [--limit 15] [--no-headless] [--keywords "A,B"] [--no-ocr]

默认带 DeepSeek 预筛与真人节奏；长期运行请用 /admin 的抓取队列（每日上限、活跃时段、验证码冷却）。

首次运行加 --no-headless 扫码登录，登录态保存在 ~/.xhs_browser_profile/。
抓完默认紧接着跑 OCR 阶段（本地 PaddleOCR，不调用模型 API）。
"""
import argparse

import _bootstrap  # noqa: F401

from agents import ingest_pipeline
from infra import settings
from infra.db import Store


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keywords", default=None, help="逗号分隔；默认读 config/keywords.yaml")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--per-keyword", type=int, default=None)
    ap.add_argument("--no-headless", action="store_true")
    ap.add_argument("--no-ocr", action="store_true")
    a = ap.parse_args()
    pol = settings.policies()
    kws = [k.strip() for k in a.keywords.split(",")] if a.keywords else settings.keywords()
    store = Store()
    from infra.llm import get_llm
    r = ingest_pipeline.scrape(store, kws, min(a.limit or pol.scrape.round_limit, pol.scrape.daily_cap),
                               a.per_keyword or pol.scrape.per_keyword, headless=not a.no_headless,
                               delay=tuple(pol.scrape.delay_seconds), llm=get_llm(), policies=pol)
    print("抓取完成：", r)
    if not a.no_ocr:
        from infra.ocr import ocr_image
        ctx = ingest_pipeline.Ctx(store=store, policies=pol, normalizer=None, ocr_fn=ocr_image)
        print("OCR：", ingest_pipeline.run(ctx, stages=["ocr"])["stages"])
    print("状态分布：", store.status_counts())


if __name__ == "__main__":
    main()
