import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("USE_LOCAL_MODELS", "0")

import pytest


@pytest.fixture
def store(tmp_path):
    from infra.db import Store
    return Store(tmp_path / "t.db")


@pytest.fixture
def kimi_docs():
    from skills.memory_canonical import build_canonical
    from tests.fixture_util import load_fixture
    out = {}
    for name in ("kimi_a", "kimi_b"):
        raw, ocr = load_fixture(name)
        out[name] = (raw, ocr, build_canonical(raw.post_id, raw.title, raw.body, ocr, raw.tags))
    return out


@pytest.fixture
def indexed(store):
    """两篇 Kimi 样例 + 一篇非面经，跑完整条入库流水线（mock LLM、内存向量库）。返回 (store, ctx)。"""
    from tests.test_pipeline import _ctx, _seed
    from agents import ingest_pipeline
    ctx = _ctx(store, _seed(store))
    ingest_pipeline.run(ctx)
    return store, ctx


@pytest.fixture
def deps(indexed):
    from agents.rag_search_agent import Deps
    from infra.reranker import NoopReranker
    store, ctx = indexed
    return Deps(store=store, vector=ctx.vector, emb=ctx.emb, reranker=NoopReranker(),
                normalizer=ctx.normalizer, policies=ctx.policies, llm=None)
