import json

from agents.rag_search_agent import run
from agents.rag_state import SearchState
from domain.fidelity import is_verbatim
from infra.llm import FakeLLM


def _run(deps, query, time_range="all", **kw):
    events = []
    st = run(SearchState(query=query, time_range=time_range, **kw), lambda e, **d: events.append((e, d)), deps)
    return st, events


def test_company_browse_returns_full_posts(deps):
    st, ev = _run(deps, "Kimi AI 产品面经")
    names = [e for e, _ in ev]
    assert names.index("posts_ready") < names.index("done")      # 原文页先于总结
    assert st.conditions.company_ids == ["kimi"] and st.conditions.topic is None
    assert len(st.posts) == 2
    # 原文页题目与 Memory 原文逐字一致
    for p in st.posts:
        doc = deps.store.get_canonical(p.post_id)
        for e in p.events:
            for q in e.questions:
                assert is_verbatim(q.text, doc.text)
    assert st.verdict == "insufficient"           # 2 篇 < 3，已放宽到无可放宽
    assert st.answer and st.answer.blocks


def test_topic_search_hits(deps):
    st, _ = _run(deps, "Kimi 面试里关于评测的问题")
    hit_texts = [q.text for p in st.posts for e in p.events for q in e.questions if q.hit]
    assert any("评测" in t for t in hit_texts)


def test_empty(deps):
    st, ev = _run(deps, "字节跳动 AI 战略 面经", time_range="3m")
    assert st.verdict == "empty"
    assert ev[-1][0] == "done" and ev[-1][1]["empty"] is True
    assert st.relax_log   # 告诉用户放宽了什么


def test_relax_time(deps):
    st, _ = _run(deps, "Kimi 产品面经", time_range="3m")
    assert any("近 3 个月" in x for x in st.relax_log)


def test_llm_answer_with_cite_check(deps):
    def fake(system, user):
        if "查询理解" in system:
            return json.dumps({"company_raw": ["Kimi"], "role_raw": [], "level": None, "topic": "评测",
                               "intent": "推理型", "user_profile": "agent 初学者"}, ensure_ascii=False)
        qid = next(l.split("[")[1].split("]")[0] for l in user.split("\n") if l.startswith("  - [") and "评测的维度" in l)
        return json.dumps({"sample_note": "x", "blocks": [
            {"kind": "面经原文", "text": "面试官问过「有哪些评测的维度」", "citations": [{"qid": qid, "quote": "有哪些评测的维度"}]},
            {"kind": "AI分析", "text": "编造的「不存在的原文」", "citations": [{"qid": qid}]},
        ]}, ensure_ascii=False)
    deps.llm = FakeLLM(fake)
    deps.understand_prompt = "你是面经搜索系统的查询理解模块"
    deps.answer_prompt = "你是总结助手"
    st, _ = _run(deps, "Kimi 评测怎么答更好？我是 agent 初学者")
    kinds = [b.kind for b in st.answer.blocks]
    assert kinds == ["面经原文"]           # 伪造引号的 block 在重试后仍不通过 → 删除
    assert st.answer.sample_note.startswith("基于 ")
