from eval.eval_chunk import compare
from skills.core_prechunk import rule_chunk
from tests.fixture_util import load_chunk_result


def test_compare_self_is_perfect():
    g = load_chunk_result("kimi_a")
    r = compare(g, g)
    assert r["event"][2] == 1.0 and r["question"][2] == 1.0 and r["doc_type"] == 1


def test_rule_baseline_worse(kimi_docs):
    g = load_chunk_result("kimi_b")
    r = compare(rule_chunk(kimi_docs["kimi_b"][2].lines), g)
    assert r["event"][2] < 1.0 or r["question"][2] < 1.0


def test_fidelity_check(indexed):
    from eval.eval_answer import fidelity_check
    store, _ = indexed
    assert fidelity_check(store)["verbatim_rate"] == 1.0
