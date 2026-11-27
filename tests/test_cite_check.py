from domain.schemas import Answer, AnswerBlock, Citation
from skills.rag_cite_check import cite_check

ALLOWED = {"p-E1-Q3": {"text": "3、对prompt的输出结果/项目的输出结果有哪些评测的维度？"},
           "p-E1-Q6": {"text": "6、为什么没有考虑用Agent？"}}


def _ans(*blocks):
    return Answer(sample_note="n", blocks=list(blocks))


def test_good_block_kept():
    b = AnswerBlock(kind="高频考点", text="常问「有哪些评测的维度」",
                    citations=[Citation(qid="p-E1-Q3", quote="有哪些评测的维度")])
    assert len(cite_check(_ans(b), ALLOWED).blocks) == 1


def test_fake_quote_removed():
    b = AnswerBlock(kind="高频考点", text="常问「评测有哪些维度」", citations=[Citation(qid="p-E1-Q3")])
    assert cite_check(_ans(b), ALLOWED).blocks == []


def test_unknown_qid_removed():
    b = AnswerBlock(kind="流程", text="一共两轮", citations=[Citation(qid="nope")])
    assert cite_check(_ans(b), ALLOWED).blocks == []


def test_no_citation_removed():
    b = AnswerBlock(kind="AI分析", text="建议多准备", citations=[])
    assert cite_check(_ans(b), ALLOWED).blocks == []


def test_bad_quote_field_removed():
    b = AnswerBlock(kind="追问链", text="会追问", citations=[Citation(qid="p-E1-Q6", quote="为啥不用Agent")])
    assert cite_check(_ans(b), ALLOWED).blocks == []


def test_retry_then_keep():
    bad = AnswerBlock(kind="流程", text="x", citations=[])
    good = AnswerBlock(kind="流程", text="x", citations=[Citation(qid="p-E1-Q6")])
    calls = []

    def regen(errs):
        calls.append(errs)
        return _ans(good)
    out = cite_check(_ans(bad), ALLOWED, regen)
    assert len(calls) == 1 and out.blocks == [good]
