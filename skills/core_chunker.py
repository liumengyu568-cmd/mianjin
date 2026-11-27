"""③ LLM 按行号标注（§6.2）。LLM 只返回行号和字段，不返回原文文字。

- temperature=0，JSON 模式，ChunkResult 校验，解析失败重试 1 次（在 infra/llm 内）；
- 校验失败时由 agents 层把错误列表传回 errors 参数再调一次；
- 超过 max_lines 行时按图片边界分批，每批附上一批最后一个事件的头信息，程序合并同一事件。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from domain.schemas import CanonicalDoc, ChunkEvent, ChunkResult, Hint, ValidationIssue
from infra.llm import LLMClient


@dataclass
class ChunkUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0


def render_lines(doc: CanonicalDoc, start: int = 0, end: Optional[int] = None) -> str:
    end = len(doc.lines) if end is None else end
    return "\n".join(f"[L{i}] {doc.lines[i]}" for i in range(start, end))


def _batches(doc: CanonicalDoc, max_lines: int) -> list[tuple[int, int]]:
    n = len(doc.lines)
    if n <= max_lines:
        return [(0, n)]
    # 候选切点：OCR 图片边界
    cuts = [r.line for i, r in enumerate(doc.line_map)
            if r.src == "ocr" and (i == 0 or doc.line_map[i - 1].src != "ocr"
                                    or doc.line_map[i - 1].img_idx != r.img_idx)]
    out, s = [], 0
    while s < n:
        e = min(s + max_lines, n)
        if e < n:
            inner = [c for c in cuts if s < c <= e]
            if inner:
                e = inner[-1]
        out.append((s, e))
        s = e
    return out


def format_hints(hints: list[Hint]) -> str:
    by_line: dict[int, list[str]] = {}
    for h in hints:
        by_line.setdefault(h.line, []).append(f"{h.type}={h.value}" if h.type != "meta" else "meta")
    return "；".join(f"L{l} " + " ".join(v) for l, v in sorted(by_line.items()))


def build_user_prompt(doc: CanonicalDoc, hints: list[Hint], span: tuple[int, int],
                      prev_header: Optional[ChunkEvent] = None,
                      errors: Optional[list[ValidationIssue]] = None) -> str:
    s, e = span
    parts = []
    if doc.tags:
        parts.append("话题标签：" + " ".join("#" + t for t in doc.tags))
    if s > 0:
        parts.append(f"（长文分批：这是第 L{s}–L{e - 1} 行；标题行为 [L0] {doc.lines[0]}）")
        if prev_header:
            parts.append(f"上一批最后一个事件：公司={prev_header.company} 岗位={prev_header.role} "
                         f"轮次={prev_header.round}。若本批开头是它的延续，请沿用相同字段。")
    parts.append(render_lines(doc, s, e))
    hs = [h for h in hints if s <= h.line < e]
    if hs:
        parts.append("规则提示：" + format_hints(hs))
    if errors:
        parts.append("上一次输出未通过校验，请修正以下问题后重新输出完整 JSON：\n" +
                     "\n".join(f"- [{x.code}] {x.message}" for x in errors))
    return "\n\n".join(parts)


def _same_event(a: ChunkEvent, b: ChunkEvent) -> bool:
    return (b.round is None or b.round == a.round) and (b.company is None or b.company == a.company)


def chunk(doc: CanonicalDoc, hints: list[Hint], llm: LLMClient, system_prompt: str,
          max_lines: int = 200, errors: Optional[list[ValidationIssue]] = None,
          retry: int = 1) -> tuple[ChunkResult, ChunkUsage]:
    usage = ChunkUsage()
    merged: Optional[ChunkResult] = None
    for span in _batches(doc, max_lines):
        prev = merged.events[-1] if merged and merged.events else None
        user = build_user_prompt(doc, hints, span, prev, errors)
        r = llm.chat_json(system_prompt, user, ChunkResult, retry=retry, temperature=0)
        usage.prompt_tokens += r.prompt_tokens
        usage.completion_tokens += r.completion_tokens
        usage.calls += 1
        res = r.parsed
        if merged is None:
            merged = res
            continue
        if res.doc_type == "面试记录":
            merged.doc_type = "面试记录"
        evs = list(res.events)
        if prev and evs and _same_event(prev, evs[0]) and not evs[0].lines.start <= prev.lines.end:
            first = evs.pop(0)
            off = len(prev.questions)
            for q in first.questions:
                if q.follow_up_of is not None and q.follow_up_of >= 0:
                    q.follow_up_of += off
            prev.lines.end = first.lines.end
            prev.questions.extend(first.questions)
        merged.events.extend(evs)
    return merged or ChunkResult(doc_type="其他"), usage
