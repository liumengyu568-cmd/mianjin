"""④ 搜索 Agent 状态（§7.1）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

from domain.schemas import Answer, Conditions, PostView, QuestionHit
from infra.tracer import Trace

TimeRange = Literal["3m", "6m", "1y", "all"]
Verdict = Literal["enough", "insufficient", "too_broad", "empty"]


@dataclass
class SearchState:
    query: str
    context: dict = field(default_factory=dict)
    time_range: TimeRange = "all"
    conditions: Optional[Conditions] = None
    filters: dict = field(default_factory=dict)      # 当前实际用的过滤条件
    user_filters: dict = field(default_factory=dict)  # 前端点「细化建议」带回的条件
    hits: list[QuestionHit] = field(default_factory=list)
    posts: list[PostView] = field(default_factory=list)
    verdict: Optional[Verdict] = None
    relax_log: list[str] = field(default_factory=list)
    relaxed: list[str] = field(default_factory=list)  # 已执行过的放宽阶梯
    round: int = 0
    answer: Optional[Answer] = None
    refine_actions: list[dict] = field(default_factory=list)
    trace: Trace = field(default_factory=lambda: Trace("search"))
