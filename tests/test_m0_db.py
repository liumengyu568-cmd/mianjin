from domain.models import PostStatus
from domain.schemas import RawPost
from infra.tracer import Trace


def test_tables_created_and_insert_idempotent(store):
    raw = RawPost(post_id="p1", url="u", title="t", body="b")
    assert store.insert_post(raw) is True
    assert store.insert_post(raw) is False
    assert store.posts_in_status(PostStatus.SCRAPED)[0].post_id == "p1"
    store.set_status("p1", PostStatus.OCR_DONE, "v1")
    assert store.get_post("p1").status == PostStatus.OCR_DONE


def test_tracer_records_spans():
    tr = Trace("x")
    with tr.span("a", k=1):
        pass
    tr.add_tokens(10, 5)
    d = tr.to_dict()
    assert d["steps"][0]["step"] == "a" and d["tokens"]["prompt"] == 10


def test_policies_load():
    from infra.settings import policies
    p = policies()
    assert p.judge.min_posts == 3 and p.cluster.sim_threshold == 0.85
    assert "round" in p.prechunk_patterns
