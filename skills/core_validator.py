"""③ 切块截取与校验（§6.3）。

materialize：按 LLM 给的行号从规范原文**程序截取**题目原文，保证逐字一致；
validate：行号合法 / 事件不重叠 / 题目连续 / 覆盖率 / 字段有据 / 追问引用。
"""
from __future__ import annotations

import re
from typing import Optional

from domain.fidelity import slice_lines
from domain.models import Event, Question
from domain.schemas import CanonicalDoc, ChunkResult, LineSpan, ValidationIssue

QNO_INLINE = re.compile(r"(?:(?<=^)|(?<=[\s；;。？?！!]))(?:(\d{1,2})\s*[、.．)）](?!\d)|[Qq](\d{1,2})\b)")
NOTE_RX = re.compile(r"[（(][^）)]{4,}[）)]")
HEADER_RX = re.compile(
    r"^\s*(一|二|三|四|终|HR|hr|Hr|交叉|主管|leader|Leader)\s*面"      # 轮次标题
    r"|(\d+)\s*(min|mins|分钟)"                                          # 时长
    r"|^\s*[一二三四五六七八九十]+\s*[、.．]\s*[^？?]{1,15}$"            # 小标题：二、项目深挖
    r"|^\s*[【\[][^】\]]{1,20}[】\]]\s*$"                                # 小标题：【八股】
    r"|^\s*[^？?]{1,15}[:：]\s*$"                                       # 小标题：项目部分：
    r"|^\s*\d{1,2}\s*[:：]\s*\d{2}(\s*[:：]\s*\d{2})?\s*$"               # 时间戳：5:39 / 00:12:30
)
# 顺序敏感：先判否定（「未通过」包含「通过」）
OUTCOME_MAP = {"未通过": "未通过", "挂": "未通过", "凉": "未通过", "感谢信": "未通过",
               "已offer": "已offer", "offer": "已offer", "oc": "已offer", "通过": "已offer"}


def normalize_outcome(o: Optional[str]) -> str:
    if not o:
        return "未披露"
    t = o.strip().lower().replace(" ", "")
    for k, v in OUTCOME_MAP.items():
        if k in t:
            return v
    return "未披露"


def split_inline(line: str, nos: list[Optional[str]]) -> Optional[list[str]]:
    """一行多题：按题号在行内切分。题号定位失败返回 None（调用方回退为整行）。"""
    marks = [(m.start(), m.group(1) or m.group(2)) for m in QNO_INLINE.finditer(line)]
    pos: list[int] = []
    j = 0
    for no in nos:
        while j < len(marks) and (no is not None and marks[j][1] != no):
            j += 1
        if j >= len(marks):
            return None
        pos.append(marks[j][0])
        j += 1
    pos[0] = 0
    pos.append(len(line))
    segs = [line[pos[i]:pos[i + 1]].strip() for i in range(len(nos))]
    return segs if all(segs) else None


def _question_texts(doc: CanonicalDoc, qs) -> list[str]:
    texts: list[Optional[str]] = [None] * len(qs)
    i = 0
    while i < len(qs):
        span = qs[i].lines
        j = i
        while j + 1 < len(qs) and qs[j + 1].lines.start == span.start and qs[j + 1].lines.end == span.end:
            j += 1
        if j > i and span.start == span.end:
            segs = split_inline(doc.lines[span.start], [q.original_no for q in qs[i:j + 1]])
            for k in range(i, j + 1):
                texts[k] = segs[k - i] if segs else doc.lines[span.start]
        else:
            for k in range(i, j + 1):
                texts[k] = slice_lines(doc.lines, qs[k].lines.start, qs[k].lines.end)
        i = j + 1
    return texts  # type: ignore[return-value]


def materialize(doc: CanonicalDoc, result: ChunkResult) -> tuple[list[Event], list[Question]]:
    events: list[Event] = []
    questions: list[Question] = []
    for ei, ce in enumerate(result.events):
        eid = f"{doc.post_id}-E{ei + 1}"
        bg_text = None
        if ce.background_lines:
            bl = slice_lines(doc.lines, ce.background_lines.start, ce.background_lines.end)
            bg_text = ce.background.strip() if ce.background and ce.background.strip() in bl else bl
        events.append(Event(
            event_id=eid, post_id=doc.post_id, seq=ei,
            company_raw=ce.company, role_raw=ce.role, level=ce.level or "未披露",
            round=ce.round, duration=ce.duration,
            outcome=normalize_outcome(ce.outcome), outcome_src=ce.outcome_from if ce.outcome else "未披露",
            background_text=bg_text, background_src=ce.background_from if bg_text else "未披露",
            line_start=ce.lines.start, line_end=ce.lines.end))
        texts = _question_texts(doc, ce.questions)
        qids = [f"{eid}-Q{qi + 1}" for qi in range(len(ce.questions))]
        for qi, (cq, text) in enumerate(zip(ce.questions, texts)):
            note = None
            scope = text
            if cq.note_lines:
                nl = slice_lines(doc.lines, cq.note_lines.start, cq.note_lines.end)
                scope = nl if nl in text else text
            m = NOTE_RX.search(scope)
            if m and m.group(0) in text:
                note = m.group(0)
            fu = None
            if cq.follow_up_of == -1:
                fu = "简历项目"
            elif cq.follow_up_of is not None and 0 <= cq.follow_up_of < qi:
                fu = qids[cq.follow_up_of]
            questions.append(Question(
                qid=qids[qi], event_id=eid, post_id=doc.post_id, seq=qi,
                original_no=cq.original_no, text=text, line_start=cq.lines.start, line_end=cq.lines.end,
                note_text=note, follow_up_of=fu, relation=cq.relation if fu else "无",
                is_meta=cq.is_meta))
    return events, questions


def _span_ok(s: Optional[LineSpan], n: int) -> bool:
    return s is None or (0 <= s.start <= s.end < n)


def validate(doc: CanonicalDoc, result: ChunkResult, min_coverage: float = 0.8,
             header_rx: re.Pattern = HEADER_RX) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    n = len(doc.lines)
    if result.doc_type != "面试记录":
        return issues
    if not result.events:
        issues.append(ValidationIssue(code="no_events", message="doc_type 为面试记录但 events 为空"))
        return issues

    # 1. 行号合法
    for ei, e in enumerate(result.events):
        spans = [("事件", e.lines, None), ("背景", e.background_lines, None)]
        spans += [("题目", q.lines, qi) for qi, q in enumerate(e.questions)]
        spans += [("自述", q.note_lines, qi) for qi, q in enumerate(e.questions)]
        for name, s, qi in spans:
            if not _span_ok(s, n):
                issues.append(ValidationIssue(code="bad_lines", event=ei, question=qi,
                                              message=f"事件{ei} {name}行号越界：{s.start}-{s.end}（总行数 {n}）"))
    if issues:
        return issues

    # 2. 事件不重叠
    evs = sorted(enumerate(result.events), key=lambda x: x[1].lines.start)
    for (ia, a), (ib, b) in zip(evs, evs[1:]):
        if b.lines.start <= a.lines.end:
            issues.append(ValidationIssue(code="event_overlap", event=ib,
                                          message=f"事件{ia}（L{a.lines.start}-{a.lines.end}）与事件{ib}（L{b.lines.start}-{b.lines.end}）重叠"))

    head_text = doc.lines[0] if n else ""
    tag_text = " ".join(doc.tags)
    for ei, e in enumerate(result.events):
        qs = e.questions
        if not qs:
            issues.append(ValidationIssue(code="no_questions", event=ei, message=f"事件{ei} 没有题目"))
            continue
        # 3. 题目连续
        prev_end = None
        for qi, q in enumerate(qs):
            if q.lines.start < e.lines.start or q.lines.end > e.lines.end:
                issues.append(ValidationIssue(code="q_outside", event=ei, question=qi,
                                              message=f"事件{ei} 题{qi}（L{q.lines.start}-{q.lines.end}）超出事件范围 L{e.lines.start}-{e.lines.end}"))
            if prev_end is not None:
                same_line = qs[qi - 1].lines.start == q.lines.start == q.lines.end == prev_end
                if q.lines.start <= prev_end and not same_line:
                    issues.append(ValidationIssue(code="q_overlap", event=ei, question=qi,
                                                  message=f"事件{ei} 题{qi} 与上一题重叠或乱序"))
                for gap in range(prev_end + 1, q.lines.start):
                    if not header_rx.search(doc.lines[gap]):
                        issues.append(ValidationIssue(code="q_gap", event=ei, question=qi,
                                                      message=f"事件{ei} 题{qi - 1} 与题{qi} 之间的 L{gap} 未被覆盖：{doc.lines[gap][:30]}"))
            prev_end = max(prev_end or -1, q.lines.end)
        # 4. 覆盖率
        covered = set()
        for q in qs:
            covered.update(range(q.lines.start, q.lines.end + 1))
        total = e.lines.end - e.lines.start + 1
        cov = len(covered & set(range(e.lines.start, e.lines.end + 1))) / total
        if cov < min_coverage:
            issues.append(ValidationIssue(code="low_coverage", event=ei,
                                          message=f"事件{ei} 题目覆盖率 {cov:.2f} < {min_coverage}"))
        # 5. 字段有据
        ev_text = slice_lines(doc.lines, e.lines.start, e.lines.end)
        scope = "\n".join([ev_text, head_text, tag_text])
        if e.background_lines:
            scope += "\n" + slice_lines(doc.lines, e.background_lines.start, e.background_lines.end)
        for field in ("company", "role", "round"):
            v = getattr(e, field)
            if v and v not in scope:
                issues.append(ValidationIssue(code="field_unfounded", event=ei,
                                              message=f"事件{ei} 的 {field}「{v}」不在事件原文、标题或标签中"))
        if e.background and e.background_lines:
            bl = slice_lines(doc.lines, e.background_lines.start, e.background_lines.end)
            if e.background.strip() not in bl:
                issues.append(ValidationIssue(code="field_unfounded", event=ei,
                                              message=f"事件{ei} 的 background「{e.background}」不在 background_lines 中"))
        # 6. 追问引用
        for qi, q in enumerate(qs):
            f = q.follow_up_of
            if f is not None and not (f == -1 or 0 <= f < qi):
                issues.append(ValidationIssue(code="bad_follow_up", event=ei, question=qi,
                                              message=f"事件{ei} 题{qi} 的 follow_up_of={f} 必须指向更早的题或 -1"))
    return issues
