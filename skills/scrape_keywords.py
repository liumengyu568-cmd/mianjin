"""① 搜索词运营：统计每个搜索词的有效入库率，并让 DeepSeek 按覆盖缺口提出新搜索词。

「AI 在线搜索」的核心是由 AI 决定搜什么，而不是由 AI 去点网页：这里只调用 LLM 生成文字，不碰平台。
"""
from __future__ import annotations

import logging
import re
from collections import Counter, defaultdict
from typing import Optional

from pydantic import BaseModel

log = logging.getLogger(__name__)

VALID = {"indexed", "consolidated", "validated"}           # 入库（或即将入库）= 真面经
INVALID_HINT = "非面试记录"


def card_outcome(status: Optional[str], error: str = "") -> Optional[bool]:
    """点开的帖子最终是不是面经：True / False / None（还在流水线里，未定）。"""
    if status in VALID:
        return True
    if status == "archived" and INVALID_HINT in (error or ""):
        return False
    if status == "archived":        # 搬运重复：内容是面经，但不算这次的有效产出
        return False
    return None


def keyword_yield(cards: list, post_status: dict[str, tuple[str, str]], low_min_clicks: int = 5,
                  low_rate: float = 0.3) -> list[dict]:
    """按搜索词汇总：卡片数、预筛跳过数、点开数、有效数、有效入库率；点开足够多但有效率低的标为低产出。"""
    agg: dict[str, Counter] = defaultdict(Counter)
    for c in cards:
        a = agg[c.keyword]
        a["cards"] += 1
        a["skipped"] += int(not c.planned and not c.audit)
        if c.clicked:
            a["clicked"] += 1
            st, err = post_status.get(c.post_id, (None, ""))
            o = card_outcome(st, err)
            a["valid"] += int(o is True)
            a["invalid"] += int(o is False)
            a["pending"] += int(o is None)
    out = []
    for kw, a in agg.items():
        decided = a["valid"] + a["invalid"]
        rate = a["valid"] / decided if decided else None
        out.append({"keyword": kw, **dict(a), "rate": rate,
                    "low": bool(rate is not None and a["clicked"] >= low_min_clicks and rate < low_rate)})
    return sorted(out, key=lambda x: (-(x["rate"] or 0), -x["clicked"]))


def prefilter_quality(cards: list, post_status: dict[str, tuple[str, str]]) -> dict:
    """精确率：按清单点开的帖子里真面经的比例；漏检估计：抽查点开的帖子里真面经的比例。"""
    def rate(rows):
        outs = [card_outcome(*post_status.get(c.post_id, (None, ""))) for c in rows]
        dec = [o for o in outs if o is not None]
        return (sum(dec) / len(dec) if dec else None), len(dec)
    planned = [c for c in cards if c.clicked and c.planned and not c.audit]
    audits = [c for c in cards if c.clicked and c.audit]
    p, np_ = rate(planned)
    m, nm = rate(audits)
    by_src = Counter(c.source for c in cards)
    return {"cards": len(cards), "clicked": sum(c.clicked for c in cards),
            "skipped": sum(1 for c in cards if not c.planned and not c.audit),
            "precision": p, "precision_n": np_, "miss_rate": m, "audit_n": nm,
            "by_source": dict(by_src), "by_label": dict(Counter(c.label for c in cards))}


class _KW(BaseModel):
    keyword: str
    reason: str = ""


class KeywordsOut(BaseModel):
    keywords: list[_KW] = []


def _norm(k: str) -> str:
    return "".join(sorted(re.split(r"\s+", k.strip().lower())))


def suggest_keywords(llm, system_prompt: str, coverage: dict[str, int], yields: list[dict],
                     existing: list[str], n: int = 10) -> list[dict]:
    """让 LLM 提出新搜索词；去掉与已有词重复（含只调换顺序）、过长、含招聘类字眼的。"""
    if llm is None:
        return []
    cov = "\n".join(f"- {k}：{v} 篇" for k, v in sorted(coverage.items(), key=lambda x: x[1])) or "（库为空）"
    def _rate(y):
        return "未知" if y["rate"] is None else format(y["rate"], ".0%")
    yl = "\n".join(f"- {y['keyword']}：点开 {y.get('clicked', 0)}，有效率 {_rate(y)}" for y in yields[:30]) or "（暂无）"
    user = (f"## 当前库覆盖（公司 → 已入库帖子数）\n{cov}\n\n## 已有搜索词与有效入库率\n{yl}\n\n"
            f"## 其他已有搜索词\n" + "、".join(existing[:60]) + f"\n\n请给出 {n} 个新搜索词。")
    r = llm.chat_json(system_prompt, user, KeywordsOut, retry=1, temperature=0.3)
    seen = {_norm(k) for k in existing}
    out = []
    for k in r.parsed.keywords:
        kw = re.sub(r"\s+", " ", k.keyword).strip()
        if not kw or len(kw.replace(" ", "")) > 16 or _norm(kw) in seen:
            continue
        if any(w in kw for w in ("招聘", "内推", "题库", "课程", "简历", "真题")):
            continue
        seen.add(_norm(kw))
        out.append({"keyword": kw, "reason": k.reason[:30]})
    return out[:n]
