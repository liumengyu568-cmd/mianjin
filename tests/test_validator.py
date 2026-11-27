from skills.core_validator import validate
from tests.fixture_util import load_chunk_result


def _codes(doc, r):
    return {i.code for i in validate(doc, r)}


def test_out_of_range(kimi_docs):
    doc = kimi_docs["kimi_a"][2]
    r = load_chunk_result("kimi_a")
    r.events[0].questions[0].lines.end = 999
    assert "bad_lines" in _codes(doc, r)


def test_overlap(kimi_docs):
    doc = kimi_docs["kimi_a"][2]
    r = load_chunk_result("kimi_a")
    r.events[1].lines.start = 9
    assert "event_overlap" in _codes(doc, r)


def test_fake_company(kimi_docs):
    doc = kimi_docs["kimi_a"][2]
    r = load_chunk_result("kimi_a")
    r.events[0].company = "字节跳动"
    assert "field_unfounded" in _codes(doc, r)


def test_gap_and_coverage(kimi_docs):
    doc = kimi_docs["kimi_a"][2]
    r = load_chunk_result("kimi_a")
    del r.events[0].questions[3:5]
    c = _codes(doc, r)
    assert "q_gap" in c and "low_coverage" in c


def test_bad_follow_up(kimi_docs):
    doc = kimi_docs["kimi_a"][2]
    r = load_chunk_result("kimi_a")
    r.events[0].questions[1].follow_up_of = 5
    assert "bad_follow_up" in _codes(doc, r)


def test_non_interview_skips(kimi_docs):
    doc = kimi_docs["kimi_a"][2]
    r = load_chunk_result("kimi_a")
    r.doc_type = "题库合集"
    assert validate(doc, r) == []
