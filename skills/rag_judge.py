"""④ 第 5 步：证据判断（规则，§7.3）。"""
from __future__ import annotations

from domain.policies import JudgePolicy


def judge(n_posts: int, has_company: bool, can_relax: bool, policy: JudgePolicy = JudgePolicy()) -> str:
    if n_posts == 0 and not can_relax:
        return "empty"
    if n_posts < policy.min_posts:
        return "insufficient"
    if n_posts > policy.too_broad_posts and not has_company:
        return "too_broad"
    return "enough"
