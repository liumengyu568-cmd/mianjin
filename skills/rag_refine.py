"""④ 宽查询细化建议（规则，§7.3）：统计命中帖子里的公司、级别分布，生成可点击建议。"""
from __future__ import annotations

from collections import Counter

from domain.schemas import PostView


def refine(posts: list[PostView], normalizer, top_n: int = 3) -> list[dict]:
    """返回 [{label, filters}]，前端点击后带 filters 重新请求。"""
    comp: Counter = Counter()
    level: Counter = Counter()
    for p in posts:
        seen_c, seen_l = set(), set()
        for e in p.events:
            cid = normalizer.normalize_company(e.summary.company) if e.summary.company != "未披露" else None
            if cid and cid not in seen_c:
                comp[cid] += 1
                seen_c.add(cid)
            if e.summary.level in ("实习", "校招", "社招") and e.summary.level not in seen_l:
                level[e.summary.level] += 1
                seen_l.add(e.summary.level)
    out = [{"label": f"只看 {normalizer.company_name(c) or c}", "filters": {"company_ids": [c]}}
           for c, _ in comp.most_common(top_n)]
    out += [{"label": f"只看{lv}", "filters": {"level": lv}} for lv, _ in level.most_common()]
    return out
