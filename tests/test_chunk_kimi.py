from domain.fidelity import is_verbatim
from infra.llm import FakeLLM
from skills.core_chunker import chunk
from skills.core_prechunk import prechunk
from skills.core_validator import materialize, validate
from tests.fixture_util import load_chunk_output, load_chunk_result


def test_kimi_samples_verbatim(kimi_docs):
    for name, (_, _, doc) in kimi_docs.items():
        llm = FakeLLM([load_chunk_output(name)])
        res, usage = chunk(doc, prechunk(doc.lines), llm, "sys")
        assert usage.calls == 1
        assert validate(doc, res) == [], name
        events, qs = materialize(doc, res)
        for q in qs:
            assert is_verbatim(q.text, doc.text), q.text
            if q.note_text:
                assert q.note_text in q.text


def test_kimi_a_details(kimi_docs):
    doc = kimi_docs["kimi_a"][2]
    events, qs = materialize(doc, load_chunk_result("kimi_a"))
    assert [e.round for e in events] == ["一面", "二面"]
    assert events[0].background_text == "文转码找实习" and events[0].background_src == "标题"
    assert events[0].outcome == "已offer"
    q2 = qs[1]
    assert q2.text.endswith("（这里我讲了自己用dify搭的微信小程序，讲得比较细）")
    assert q2.note_text == "（这里我讲了自己用dify搭的微信小程序，讲得比较细）"
    q6 = qs[5]
    assert q6.follow_up_of == "简历项目" and q6.relation == "原文明确"
    assert qs[2].follow_up_of == qs[1].qid
    # 原文编号重复（二面两个 7）保留原编号，用 qid 区分
    e2 = [q for q in qs if q.event_id == events[1].event_id]
    assert [q.original_no for q in e2][-2:] == ["7", "7"] and e2[-1].qid != e2[-2].qid


def test_kimi_b_inline_split(kimi_docs):
    doc = kimi_docs["kimi_b"][2]
    events, qs = materialize(doc, load_chunk_result("kimi_b"))
    assert qs[2].text == "3. 怎么评估大模型回答的质量？"
    assert qs[3].text == "4. 线上badcase怎么处理"
    assert qs[1].note_text == "（我讲的是智能客服的意图识别）"
    assert events[0].background_text.startswith("个人bg") and events[0].outcome == "未通过"
