"""① 点开前预筛：规则粗筛 → DeepSeek 批量判型 → 排点击顺序 → 判断这个词是否搜到头。

只使用搜索结果页本来就加载的卡片信息（标题、作者、点赞、笔记类型），不向平台多发请求。
LLM 只做「是不是面经」的分类（温度 0），不参与抓取动作本身。
"""
from __future__ import annotations

import logging
import random
import re
from typing import Literal, Optional

from pydantic import BaseModel

from domain.schemas import SearchHit

log = logging.getLogger(__name__)

Label = Literal["面经", "疑似", "非面经"]


class CardJudgement(BaseModel):
    post_id: str
    label: Label
    confidence: float = 0.5
    company: Optional[str] = None
    round: Optional[str] = None
    reason: str = ""
    source: Literal["rule", "llm", "fallback"] = "llm"


class _Item(BaseModel):
    id: str
    label: Label
    confidence: float = 0.5
    company: Optional[str] = None
    round: Optional[str] = None
    reason: str = ""


class PrefilterOut(BaseModel):
    items: list[_Item] = []


# ── ① 规则粗筛 ────────────────────────────────────────────────

def _bigrams(s: str) -> set[str]:
    t = re.sub(r"\W+", "", (s or "").lower())
    return {t[i:i + 2] for i in range(len(t) - 1)} or {t}


def similar_title(a: str, b: str, thr: float = 0.8) -> bool:
    x, y = _bigrams(a), _bigrams(b)
    return bool(x and y) and len(x & y) / len(x | y) >= thr


def rule_filter(hits: list[SearchHit], known_ids: set[str], known_titles: list[str],
                exclude_words: list[str], skip_video: bool = True
                ) -> tuple[list[SearchHit], list[CardJudgement]]:
    """返回 (需要交给 LLM 判断的卡片, 被规则直接排除的卡片判定)。"""
    keep, out = [], []
    for h in hits:
        why = None
        if h.post_id in known_ids:
            why = "已在库中"
        elif skip_video and h.note_type == "video":
            why = "视频笔记"
        elif any(w and w in h.title for w in exclude_words):
            why = "命中排除词：" + next(w for w in exclude_words if w and w in h.title)
        elif h.title and any(similar_title(h.title, t) for t in known_titles):
            why = "疑似搬运（标题与库内相似）"
        if why:
            out.append(CardJudgement(post_id=h.post_id, label="非面经", confidence=1.0, reason=why, source="rule"))
        else:
            keep.append(h)
    return keep, out


# ── ② LLM 批量判型 ────────────────────────────────────────────

def format_examples(positives: list[str], negatives: list[str], k: int = 8) -> str:
    lines = [f"- 面经：{t}" for t in positives[:k]] + [f"- 非面经：{t}" for t in negatives[:k]]
    return "\n".join(lines) or "（暂无）"


def build_user_prompt(hits: list[SearchHit], keyword: str) -> str:
    rows = [f"c{i + 1}｜{h.title or '（无标题）'}｜作者：{h.author_name or '未知'}｜赞 {h.likes}"
            for i, h in enumerate(hits)]
    return f"搜索词：{keyword}\n\n" + "\n".join(rows)


def llm_classify(hits: list[SearchHit], keyword: str, llm, system_prompt: str, trace=None
                 ) -> list[CardJudgement]:
    """一页卡片一次调用。失败时全部标「疑似」（source=fallback），由调用方收紧点击上限。"""
    if not hits:
        return []
    if llm is None:
        return [CardJudgement(post_id=h.post_id, label="疑似", confidence=0.5, reason="未配置 LLM",
                              source="fallback") for h in hits]
    try:
        r = llm.chat_json(system_prompt, build_user_prompt(hits, keyword), PrefilterOut, retry=1, temperature=0)
        if trace:
            trace.add_tokens(r.prompt_tokens, r.completion_tokens)
        by_id = {it.id: it for it in r.parsed.items}
        out = []
        for i, h in enumerate(hits):
            it = by_id.get(f"c{i + 1}")
            if it is None:
                out.append(CardJudgement(post_id=h.post_id, label="疑似", confidence=0.5, reason="模型漏判",
                                         source="fallback"))
            else:
                out.append(CardJudgement(post_id=h.post_id, label=it.label,
                                         confidence=max(0.0, min(1.0, it.confidence)),
                                         company=it.company if it.company and it.company in h.title else None,
                                         round=it.round if it.round and it.round in h.title else None,
                                         reason=it.reason[:20], source="llm"))
        return out
    except Exception as e:  # noqa: BLE001
        log.warning("预筛 LLM 调用失败，退回规则：%s", e)
        return [CardJudgement(post_id=h.post_id, label="疑似", confidence=0.5, reason="LLM 调用失败",
                              source="fallback") for h in hits]


# ── ③ 点击决策 ────────────────────────────────────────────────

def cutoff_rank(hits: list[SearchHit], judged: dict[str, CardJudgement], run: int) -> Optional[int]:
    """按搜索结果顺序，连续 run 张卡片都不值得点（非面经 / 已在库），返回这段开始的位置；否则 None。
    之后的卡片视为「这个词已经搜到头」。"""
    streak = 0
    for i, h in enumerate(sorted(hits, key=lambda x: x.rank)):
        j = judged.get(h.post_id)
        if j and j.label == "非面经":
            streak += 1
            if streak >= run:
                return i - run + 1
        else:
            streak = 0
    return None


def plan_clicks(hits: list[SearchHit], judged: dict[str, CardJudgement], budget: int, keyword: str,
                min_conf: float = 0.6, include_suspect: bool = True, saturation_run: int = 8,
                fallback_budget: int = 3) -> list[tuple[SearchHit, CardJudgement]]:
    """决定点开哪些、按什么顺序：
    1) 「面经」且置信度 ≥ min_conf；2) 其余「面经」；3) 「疑似」（仅剩余预算时）。
    同档内：标题含搜索词里的词 > 搜索结果越靠前（越新/越相关）> 点赞越多。
    LLM 不可用（fallback）时最多点 fallback_budget 篇。"""
    cut = cutoff_rank(hits, judged, saturation_run)
    ordered = sorted(hits, key=lambda x: x.rank)
    if cut is not None:
        ordered = ordered[:cut]
    words = [w for w in re.split(r"\s+", keyword) if w and w != "面经"]

    def tier(h):
        j = judged[h.post_id]
        if j.label == "面经":
            return 0 if j.confidence >= min_conf else 1
        if j.label == "疑似":
            return 2
        return 9

    cands = [h for h in ordered if h.post_id in judged and tier(h) < 9 and (include_suspect or tier(h) < 2)]
    cands.sort(key=lambda h: (tier(h), -sum(w.lower() in h.title.lower() for w in words), h.rank, -h.likes))
    if all(judged[h.post_id].source == "fallback" for h in cands):
        budget = min(budget, fallback_budget)
    return [(h, judged[h.post_id]) for h in cands[:budget]]


def pick_audit(hits: list[SearchHit], judged: dict[str, CardJudgement], k: int,
               rng: random.Random = random) -> list[SearchHit]:
    """漏检抽查：从被 LLM 判为「非面经」而跳过的卡片里随机挑 k 张（规则排除的不抽）。"""
    pool = [h for h in hits if judged.get(h.post_id) and judged[h.post_id].label == "非面经"
            and judged[h.post_id].source == "llm"]
    return rng.sample(pool, min(k, len(pool)))
