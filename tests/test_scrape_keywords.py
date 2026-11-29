from domain.models import CardDecision
from infra.llm import FakeLLM
from skills.scrape_keywords import keyword_yield, prefilter_quality, suggest_keywords

ST = {"a": ("indexed", ""), "b": ("archived", "非面试记录：其他"), "c": ("canonical", ""), "d": ("indexed", ""),
      "e": ("archived", "非面试记录：其他"), "f": ("archived", "非面试记录：其他"), "g": ("archived", "非面试记录：其他"),
      "h": ("archived", "非面试记录：其他")}


def C(pid, kw, clicked=True, planned=True, audit=False, label="面经", source="llm"):
    return CardDecision(post_id=pid, keyword=kw, clicked=clicked, planned=planned, audit=audit, label=label, source=source)


def test_yield_and_low_flag():
    cards = [C("a", "K1"), C("b", "K1"), C("c", "K1"), C("x", "K1", clicked=False, planned=False, label="非面经"),
             C("d", "K2"), C("e", "K2"), C("f", "K2"), C("g", "K2"), C("h", "K2")]
    y = {r["keyword"]: r for r in keyword_yield(cards, ST)}
    assert y["K1"]["rate"] == 0.5 and y["K1"]["pending"] == 1 and y["K1"]["skipped"] == 1 and not y["K1"]["low"]
    assert y["K2"]["rate"] == 0.2 and y["K2"]["low"]


def test_quality_precision_and_miss():
    cards = [C("a", "K"), C("b", "K"), C("d", "K", audit=True, planned=False, label="非面经")]
    q = prefilter_quality(cards, ST)
    assert q["precision"] == 0.5 and q["miss_rate"] == 1.0 and q["audit_n"] == 1


def test_suggest_filters_duplicates_and_bad():
    out = ('{"keywords": [{"keyword": "月之暗面 AI产品 一面", "reason": "别名"}, {"keyword": "面经 AI产品 Kimi", "reason": "重复"},'
           '{"keyword": "Kimi 产品 内推", "reason": "x"}, {"keyword": "这是一个特别特别特别特别长的搜索词组合", "reason": "x"}]}')
    r = suggest_keywords(FakeLLM([out]), "sys", {"Kimi": 5}, [], ["Kimi AI产品 面经"])
    assert [k["keyword"] for k in r] == ["月之暗面 AI产品 一面"]
    assert suggest_keywords(None, "sys", {}, [], []) == []
