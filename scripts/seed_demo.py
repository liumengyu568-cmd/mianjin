"""把 tests/fixtures 里的样例帖子灌进数据库并跑完流水线（不需要抓取，可选不需要 API key）。

python scripts/seed_demo.py            # 用录制好的切块结果（fixture）
"""
import _bootstrap  # noqa: F401

from agents import ingest_pipeline
from domain.models import PostStatus
from infra.db import Store
from infra.llm import FakeLLM
from tests.fixture_util import FIXTURES, load_chunk_output, load_fixture


def main():
    store = Store()
    names = sorted(p.stem for p in FIXTURES.glob("*.txt"))
    outputs = {}
    for n in names:
        raw, ocr = load_fixture(n)
        if store.insert_post(raw):
            store.save_ocr_lines(raw.post_id, ocr)
            store.set_status(raw.post_id, PostStatus.OCR_DONE)
        if (FIXTURES / f"{n}.chunk.json").exists():
            outputs[raw.post_id] = load_chunk_output(n)
    ctx = ingest_pipeline.default_ctx("llm", store, with_ocr=False)

    def replay(system, user):
        # 依据 user prompt 中的标题匹配对应 fixture
        for n in names:
            raw, _ = load_fixture(n)
            if f"[L0] {raw.title}" in user and raw.post_id in outputs:
                return outputs[raw.post_id]
        return '{"doc_type": "其他", "events": []}'

    ctx.llm = FakeLLM(replay)
    print(ingest_pipeline.run(ctx))
    print("状态分布：", store.status_counts())


if __name__ == "__main__":
    main()
