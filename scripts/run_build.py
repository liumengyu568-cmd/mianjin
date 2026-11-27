"""②③ 入库流水线：python scripts/run_build.py [--limit 30] [--rebuild-from chunked] [--rule]

--rule：不调用 LLM，用纯规则切块（基线 / 无 API key 时演示用）。
--rebuild-from：prompt 升级后，把指定状态之后的数据回退重跑。
"""
import argparse
import json

import _bootstrap  # noqa: F401

from agents import ingest_pipeline
from infra.db import Store


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--rebuild-from", default=None)
    ap.add_argument("--rule", action="store_true")
    ap.add_argument("--no-ocr", action="store_true")
    a = ap.parse_args()
    store = Store()
    if a.rebuild_from:
        print(f"回退 {store.rollback_status(a.rebuild_from)} 篇帖子")
    ctx = ingest_pipeline.default_ctx("rule" if a.rule else "llm", store, with_ocr=not a.no_ocr)
    r = ingest_pipeline.run(ctx, a.limit)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    print("状态分布：", store.status_counts())
    print("切块 token：", store.chunk_token_stats(ctx.version))


if __name__ == "__main__":
    main()
