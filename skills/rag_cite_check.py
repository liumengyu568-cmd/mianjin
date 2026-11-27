"""④ 出处校验（规则，§7.3）。

- 每个 block 至少一个 citation，且 qid 必须在本次命中的帖子中；
- quote 不为空时，必须是该 qid 原文的子串（去首尾空白后严格匹配）；
- text 里用「」或 "" 包起来的片段，也必须是某个被引用 qid 原文的子串；
- 不通过的 block：先带着错误信息重试生成 1 次；仍不通过就删掉该 block，并在 trace 中记录。
"""
from __future__ import annotations

from typing import Callable, Optional

from domain.fidelity import extract_quotes, is_verbatim
from domain.schemas import Answer, AnswerBlock


def check_block(b: AnswerBlock, allowed: dict[str, dict]) -> list[str]:
    errs = []
    if not b.citations:
        errs.append(f"block「{b.text[:20]}…」没有出处")
    cited_texts = []
    for c in b.citations:
        if c.qid not in allowed:
            errs.append(f"qid {c.qid} 不在本次命中的帖子中")
            continue
        src = allowed[c.qid]["text"]
        cited_texts.append(src)
        if c.quote is not None and c.quote.strip() and not is_verbatim(c.quote, src):
            errs.append(f"qid {c.qid} 的 quote「{c.quote[:30]}」不是原文子串")
    for q in extract_quotes(b.text):
        if not any(is_verbatim(q, t) for t in cited_texts):
            errs.append(f"引号内容「{q[:30]}」不是被引用题目的逐字原文")
    return errs


def check_answer(ans: Answer, allowed: dict[str, dict]) -> dict[int, list[str]]:
    return {i: e for i, b in enumerate(ans.blocks) if (e := check_block(b, allowed))}


def cite_check(ans: Answer, allowed: dict[str, dict], regenerate: Optional[Callable[[list[str]], Answer]] = None,
               trace=None) -> Answer:
    bad = check_answer(ans, allowed)
    if bad and regenerate is not None:
        try:
            ans2 = regenerate([e for es in bad.values() for e in es])
            bad2 = check_answer(ans2, allowed)
            if len(bad2) <= len(bad):
                ans, bad = ans2, bad2
        except Exception as e:
            if trace:
                trace.log("cite_check_retry_failed", str(e))
    if bad:
        if trace:
            trace.log("cite_check_removed", f"删除 {len(bad)} 个 block",
                      removed=[{"block": ans.blocks[i].model_dump(), "errors": es} for i, es in bad.items()])
        ans = ans.model_copy(update={"blocks": [b for i, b in enumerate(ans.blocks) if i not in bad]})
    return ans
