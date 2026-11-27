"""原文保真规则（PRD §5.1）。纯函数，无外部依赖。

核心原则：展示给用户的「原文」只能是规范原文的逐字子串；系统生成内容必须显式标记。
"""
from __future__ import annotations

import re

# 只允许不改变字符的处理：去首尾空白、合并连续空格
_MULTI_SPACE = re.compile(r"[ \t　]{2,}")
# 正文里被引号包起来的片段：「」『』“”""
_QUOTE_PATTERNS = [
    re.compile(r"「([^「」]+)」"),
    re.compile(r"『([^『』]+)』"),
    re.compile(r"“([^“”]+)”"),
    re.compile(r'"([^"]+)"'),
]


def clean_line(s: str) -> str:
    """规范原文唯一允许的行处理。"""
    return _MULTI_SPACE.sub(" ", s.strip())


def is_verbatim(fragment: str, source: str) -> bool:
    """fragment 去首尾空白后必须是 source 的子串。空串视为不合法。"""
    f = (fragment or "").strip()
    return bool(f) and f in source


def extract_quotes(text: str) -> list[str]:
    out: list[str] = []
    for p in _QUOTE_PATTERNS:
        out.extend(m.group(1) for m in p.finditer(text or ""))
    return out


def slice_lines(lines: list[str], start: int, end: int) -> str:
    """按闭区间行号截取原文，行间保留换行。"""
    return "\n".join(lines[start:end + 1])


SYSTEM_KINDS = {"帖子概括", "追问关系标注", "面经总结", "AI分析"}
