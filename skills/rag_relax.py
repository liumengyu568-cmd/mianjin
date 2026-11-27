"""④ 第 6 步：放宽重检（规则，§7.3）。按阶梯逐级放宽，每次只放一级：

1. role_synonyms：岗位加入相近岗位（aliases.yaml 的 related）以及未能归一的岗位；
2. drop_level：去掉实习 / 校招 / 社招限制；
3. widen_time：3m → 6m → 1y → all。
每一级生成一条给用户看的说明。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from domain.policies import TIME_LABEL, TIME_LADDER, RelaxPolicy


@dataclass
class RelaxStep:
    name: str
    filters: dict
    description: str


def _role_synonyms(filters: dict, n_posts: int, normalizer) -> Optional[RelaxStep]:
    rids = filters.get("role_ids") or []
    if not rids or "" in rids:
        return None
    extra = [r for rid in rids for r in normalizer.related_roles(rid) if r not in rids]
    names = "、".join(filter(None, (normalizer.role_name(r) for r in extra))) or "相近岗位"
    f = dict(filters, role_ids=rids + extra + [""])
    return RelaxStep("role_synonyms", f, f"只找到 {n_posts} 篇，已把岗位放宽到{names}及未标明岗位的面经")


def _drop_level(filters: dict, n_posts: int, normalizer) -> Optional[RelaxStep]:
    if not filters.get("level"):
        return None
    return RelaxStep("drop_level", dict(filters, level=None),
                     f"「{filters['level']}」只找到 {n_posts} 篇，已去掉实习/校招/社招限制")


def _widen_time(filters: dict, n_posts: int, normalizer) -> Optional[RelaxStep]:
    tr = filters.get("time_range") or "all"
    if tr == "all":
        return None
    nxt = TIME_LADDER[TIME_LADDER.index(tr) + 1]
    return RelaxStep("widen_time", dict(filters, time_range=nxt),
                     f"{TIME_LABEL[tr]}只找到 {n_posts} 篇，已扩大到{TIME_LABEL[nxt]}")


LADDER = {"role_synonyms": _role_synonyms, "drop_level": _drop_level, "widen_time": _widen_time}


def relax(filters: dict, n_posts: int, normalizer, policy: RelaxPolicy = RelaxPolicy()) -> Optional[RelaxStep]:
    """返回下一级可执行的放宽；都不可执行时返回 None。widen_time 可重复执行直到 all。"""
    for name in policy.ladder:
        step = LADDER[name](filters, n_posts, normalizer)
        if step:
            return step
    return None


def can_relax(filters: dict, normalizer, policy: RelaxPolicy = RelaxPolicy()) -> bool:
    return relax(filters, 0, normalizer, policy) is not None
