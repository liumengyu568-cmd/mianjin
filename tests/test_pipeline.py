"""M4：流水线串通（mock LLM + 内存向量库 + 哈希 embedding）。"""
import json

from agents import ingest_pipeline
from domain.models import PostStatus
from domain.policies import Policies
from domain.schemas import RawPost
from infra.embedder import HashEmbedder
from infra.llm import FakeLLM
from infra.settings import aliases, policies
from infra.vector import InMemoryVectorStore
from skills.core_normalizer import Normalizer
from tests.fixture_util import load_chunk_output, load_fixture


def _ctx(store, outputs):
    def replay(system, user):
        for title, out in outputs.items():
            if f"[L0] {title}" in user:
                return out
        return '{"doc_type": "其他", "events": []}'
    return ingest_pipeline.Ctx(store=store, policies=policies(), normalizer=Normalizer(aliases()),
                               llm=FakeLLM(replay), emb=HashEmbedder(), vector=InMemoryVectorStore(),
                               system_prompt="sys")


def _seed(store):
    outputs = {}
    for n in ("kimi_a", "kimi_b"):
        raw, ocr = load_fixture(n)
        store.insert_post(raw)
        store.save_ocr_lines(raw.post_id, ocr)
        store.set_status(raw.post_id, PostStatus.OCR_DONE)
        outputs[raw.title] = load_chunk_output(n)
    store.insert_post(RawPost(post_id="other1", url="", title="杭州三日游攻略", body="西湖\n灵隐寺\n河坊街"))
    store.set_status("other1", PostStatus.OCR_DONE)
    return outputs


def test_pipeline_end_to_end(store):
    ctx = _ctx(store, _seed(store))
    r = ingest_pipeline.run(ctx)
    counts = store.status_counts()
    assert counts.get(PostStatus.INDEXED) == 2, (counts, r)
    assert counts.get(PostStatus.ARCHIVED) == 1
    evs = store.all_events()
    assert {e.company_id for e in evs} == {"kimi"}
    assert {e.role_id for e in evs} == {"ai_pm"}
    assert all(e.level == "实习" for e in evs)
    prof = store.get_profile("kimi", "ai_pm")
    assert prof.n_posts == 2 and prof.n_offer == 1 and prof.n_fail == 1
    assert json.loads(prof.rounds) == {"一面": 2, "二面": 2}
    assert ctx.vector.count("questions") == len([q for q in store.get_questions() if not q.is_meta])
    assert all(q.cluster_id for q in store.get_questions() if not q.is_meta)
    # 重跑幂等
    ingest_pipeline.run(ctx)
    assert store.status_counts().get(PostStatus.INDEXED) == 2


def test_validation_failure_goes_to_review(store):
    raw, ocr = load_fixture("kimi_a")
    store.insert_post(raw)
    store.set_status(raw.post_id, PostStatus.OCR_DONE)
    bad = json.loads(load_chunk_output("kimi_a"))
    bad["events"][0]["company"] = "字节跳动"
    ctx = _ctx(store, {raw.title: json.dumps(bad, ensure_ascii=False)})
    ingest_pipeline.run(ctx)
    assert store.get_post(raw.post_id).status == PostStatus.REVIEW
    assert len(store.review_items()) == 1
    assert len(ctx.llm.calls) == 2   # 首次 + 带错误重试 1 次


def test_duplicate_archived(store):
    raw, _ = load_fixture("kimi_a")
    store.insert_post(raw)
    store.insert_post(raw.model_copy(update={"post_id": "dup1"}))
    for pid in (raw.post_id, "dup1"):
        store.set_status(pid, PostStatus.OCR_DONE)
    ctx = _ctx(store, {raw.title: load_chunk_output("kimi_a")})
    ingest_pipeline.run(ctx, stages=["canonical"])
    sts = sorted(store.get_post(p).status for p in (raw.post_id, "dup1"))
    assert sts == [PostStatus.ARCHIVED, PostStatus.CANONICAL]


def test_normalizer():
    n = Normalizer(aliases())
    assert n.normalize_company("月之暗面") == "kimi"
    assert n.normalize_company("MOONSHOT ") == "kimi"
    assert n.normalize_role("AI产品经理实习") == ("ai_pm", "实习")
    assert n.normalize_role("搜推产运")[0] == "ai_pm"
    assert n.normalize_company("某不知名公司") is None


def test_approve_review(store):
    raw, _ = load_fixture("kimi_a")
    store.insert_post(raw)
    store.set_status(raw.post_id, PostStatus.OCR_DONE)
    bad = json.loads(load_chunk_output("kimi_a"))
    bad["events"][0]["company"] = "月之暗面科技"
    ctx = _ctx(store, {raw.title: json.dumps(bad, ensure_ascii=False)})
    ingest_pipeline.run(ctx)
    assert store.get_post(raw.post_id).status == PostStatus.REVIEW
    r = ingest_pipeline.approve_review(ctx, [raw.post_id])
    assert r["approved"] == [raw.post_id]
    assert store.get_post(raw.post_id).status == PostStatus.INDEXED
    doc = store.get_canonical(raw.post_id)
    assert all(q.text in doc.text for q in store.get_questions(post_id=raw.post_id))
    assert ingest_pipeline.approve_review(ctx, [raw.post_id])["approved"] == []   # 幂等
