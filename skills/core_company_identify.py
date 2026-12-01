"""③ 归一层：用户添加关注公司时识别标准名与别名（DeepSeek，温度 0）。

只负责「这是哪家公司、搜什么写法」，不碰平台。LLM 不可用或失败时原样返回输入，由用户确认后按原名搜索。
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from pydantic import BaseModel

log = logging.getLogger(__name__)


class Candidate(BaseModel):
    name: str
    aliases: list[str] = []
    note: str = ""


class IdentifyOut(BaseModel):
    is_company: bool = True
    candidates: list[Candidate] = []


def clean_name(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip())[:24]


def _clean(c: Candidate, raw: str) -> Candidate:
    name = clean_name(c.name) or raw
    seen, aliases = {name.lower()}, []
    for a in [raw] + list(c.aliases):
        a = clean_name(a)
        if a and a.lower() not in seen and len(a) <= 24:
            seen.add(a.lower())
            aliases.append(a)
    return Candidate(name=name, aliases=aliases[:5], note=(c.note or "")[:40])


def identify(raw: str, llm, system_prompt: str) -> IdentifyOut:
    raw = clean_name(raw)
    fallback = IdentifyOut(is_company=True, candidates=[Candidate(name=raw, note="未能识别，按原名搜索")])
    if llm is None:
        return fallback
    try:
        out = llm.chat_json(system_prompt, f"用户输入：{raw}", IdentifyOut, retry=1, temperature=0).parsed
    except Exception as e:  # noqa: BLE001
        log.warning("公司识别失败，按原名处理：%s", e)
        return fallback
    cands = [_clean(c, raw) for c in out.candidates[:3] if clean_name(c.name)]
    return IdentifyOut(is_company=out.is_company, candidates=cands or fallback.candidates)


def bake_keywords(name: str, aliases: list[str]) -> list[str]:
    """烤制时依次使用的搜索词：先精确（带岗位），再放宽；再试一个最常见的别名。"""
    kws = [f"{name} AI产品 面经", f"{name} 产品 面经", f"{name} 面经"]
    extra = next((a for a in aliases if a and a != name and not a.isascii()), None) or \
        next((a for a in aliases if a and a != name), None)
    if extra:
        kws.append(f"{extra} 面经")
    return kws
