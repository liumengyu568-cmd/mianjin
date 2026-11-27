"""③ 规则预切（§6.1）：用正则找候选边界。输出只作为给 LLM 的提示，不直接入库。

同时提供 rule_chunk()：纯规则切块基线，用于评测对比「纯规则 vs 规则+LLM」（PRD §6）。
"""
from __future__ import annotations

import re
from typing import Optional

from domain.schemas import ChunkEvent, ChunkQuestion, ChunkResult, Hint, LineSpan

DEFAULT_PATTERNS = {
    "round": r"^\s*(一|二|三|四|终|HR|hr|Hr|交叉|主管|leader|Leader)\s*面",
    "duration": r"(\d+)\s*(min|mins|分钟|minutes)",
    "qno": r"^\s*(?:(\d{1,2})\s*[、.．)）]|[Qq](\d{1,2})\b)",
    "background": r"(个人\s*bg|背景|bg\s*[:：])",
    "meta": r"(自我介绍|反问)",
    "follow_signal": r"(你提到|如上|深挖|追问|接着问)",
    "note": r"[（(][^）)]{4,}[）)]",
    "outcome": r"(已\s*offer|oc|OC|被挂|挂了|凉了|通过)",
}


def compile_patterns(patterns: Optional[dict[str, str]] = None) -> dict[str, re.Pattern]:
    p = dict(DEFAULT_PATTERNS)
    p.update(patterns or {})
    return {k: re.compile(v) for k, v in p.items()}


def prechunk(lines: list[str], patterns: Optional[dict[str, str]] = None) -> list[Hint]:
    pats = compile_patterns(patterns)
    hints: list[Hint] = []
    for i, line in enumerate(lines):
        for typ, rx in pats.items():
            if typ == "qno":
                for m in _iter_qno(line, rx):
                    hints.append(Hint(line=i, type="qno", value=m))
                continue
            m = rx.search(line)
            if m:
                hints.append(Hint(line=i, type=typ, value=m.group(0).strip()))
    return hints


_INLINE_QNO = re.compile(r"(?:(?<=^)|(?<=[\s；;。？?！!]))(\d{1,2})\s*[、.．)）](?!\d)")


def _iter_qno(line: str, rx: re.Pattern) -> list[str]:
    """行首题号 + 行内题号（一行多题的情况）。"""
    out = []
    m = rx.match(line)
    if m:
        out.append(m.group(1) or m.group(2))
    for m2 in _INLINE_QNO.finditer(line):
        if m2.start() > 0:
            out.append(m2.group(1))
    return out


# ── 纯规则基线 ─────────────────────────────────────────────────

def rule_chunk(lines: list[str], patterns: Optional[dict[str, str]] = None) -> ChunkResult:
    """只靠正则：遇到「X面」开新事件，遇到题号开新题，其余行并入上一题。"""
    pats = compile_patterns(patterns)
    events: list[ChunkEvent] = []
    cur: Optional[ChunkEvent] = None
    for i, line in enumerate(lines):
        if i == 0:
            continue
        rm = pats["round"].search(line)
        if rm:
            if cur:
                events.append(cur)
            dm = pats["duration"].search(line)
            cur = ChunkEvent(lines=LineSpan(start=i, end=i), round=rm.group(0).strip(),
                             duration=dm.group(0) if dm else None)
            continue
        qm = pats["qno"].match(line)
        if qm and cur is not None:
            cur.questions.append(ChunkQuestion(lines=LineSpan(start=i, end=i), original_no=qm.group(1) or qm.group(2),
                                               is_meta=bool(pats["meta"].search(line)),
                                               relation="原文明确" if pats["follow_signal"].search(line) else "无"))
            cur.lines.end = i
        elif cur is not None and cur.questions:
            cur.questions[-1].lines.end = i
            cur.lines.end = i
    if cur:
        events.append(cur)
    events = [e for e in events if e.questions]
    return ChunkResult(doc_type="面试记录" if events else "其他", events=events)
