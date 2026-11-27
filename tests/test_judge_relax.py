from domain.policies import JudgePolicy
from infra.settings import aliases
from skills.core_normalizer import Normalizer
from skills.rag_judge import judge
from skills.rag_relax import relax


def test_judge():
    p = JudgePolicy(min_posts=3, too_broad_posts=30)
    assert judge(0, True, False, p) == "empty"
    assert judge(0, True, True, p) == "insufficient"
    assert judge(2, True, True, p) == "insufficient"
    assert judge(5, True, True, p) == "enough"
    assert judge(31, False, True, p) == "too_broad"
    assert judge(31, True, True, p) == "enough"


def test_relax_ladder_order():
    n = Normalizer(aliases())
    f = {"company_ids": ["kimi"], "role_ids": ["ai_pm"], "level": "实习", "time_range": "3m"}
    names = []
    for _ in range(6):
        s = relax(f, 1, n)
        if not s:
            break
        names.append(s.name)
        f = s.filters
    assert names == ["role_synonyms", "drop_level", "widen_time", "widen_time", "widen_time"]
    assert f["time_range"] == "all" and f["level"] is None and "ai_strategy" in f["role_ids"]


def test_relax_description():
    n = Normalizer(aliases())
    s = relax({"time_range": "3m"}, 1, n)
    assert s.description == "近 3 个月只找到 1 篇，已扩大到近半年"
