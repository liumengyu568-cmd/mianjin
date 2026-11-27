"""④ 第 1-2 步：理解查询、抽取条件（§7.3）。

LLM 只输出原文写法（company_raw / role_raw），由归一层映射成 ID，不让模型编 ID。
兜底：LLM 失败或未配置时，用别名表做字符串匹配，intent 默认「检索型」。
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta
from typing import Literal, Optional

from pydantic import BaseModel

from domain.policies import TIME_DAYS
from domain.schemas import Conditions

log = logging.getLogger(__name__)


class UnderstandOut(BaseModel):
    company_raw: list[str] = []
    role_raw: list[str] = []
    level: Optional[str] = None
    topic: Optional[str] = None
    intent: Literal["检索型", "推理型"] = "检索型"
    user_profile: Optional[str] = None


_REASON = re.compile(r"(为什么|怎么看|哪种|哪个更|更合理|对比|比较|建议|如何准备|怎么准备|你觉得|区别)")
_PROFILE = re.compile(r"我是([^，。,.!！?？]{2,20})")
_GENERIC = re.compile(r"(面经|面试|经验|问题|有哪些|分享|汇总|整理|的|题|岗|实习|校招|社招|秋招|春招|\s)+")


def _rule_understand(query: str, normalizer) -> UnderstandOut:
    comps = normalizer.find_companies(query)
    roles = normalizer.find_roles(query)
    rest = query
    for a, _ in comps + roles:
        rx = r"\s*".join(re.escape(ch) for ch in a.replace(" ", ""))
        rest = re.sub(rx, " ", rest, flags=re.I)
    m = _PROFILE.search(query)
    if m:
        rest = rest.replace(m.group(0), "")
    topic = _GENERIC.sub(" ", rest).strip(" ，,。?？") or None
    return UnderstandOut(company_raw=[a for a, _ in comps], role_raw=[a for a, _ in roles],
                         level=normalizer.normalize_level(query), topic=topic,
                         intent="推理型" if _REASON.search(query) else "检索型",
                         user_profile=m.group(1).strip() if m else None)


def understand(query: str, llm, normalizer, prompt_tmpl: str = "", trace=None) -> Conditions:
    out: Optional[UnderstandOut] = None
    if llm is not None and prompt_tmpl:
        try:
            system = prompt_tmpl.replace("{companies}", normalizer.company_catalog()).replace(
                "{roles}", normalizer.role_catalog())
            r = llm.chat_json(system, query, UnderstandOut, retry=1)
            out = r.parsed
            if trace:
                trace.add_tokens(r.prompt_tokens, r.completion_tokens)
        except Exception as e:
            log.warning("查询理解 LLM 失败，走别名兜底：%s", e)
    if out is None:
        out = _rule_understand(query, normalizer)
    cids, rids = [], []
    for c in out.company_raw:
        cid = normalizer.normalize_company(c)
        if cid and cid not in cids:
            cids.append(cid)
    level = normalizer.normalize_level(out.level) if out.level else None
    for r in out.role_raw:
        rid, lv = normalizer.normalize_role(r)
        if rid and rid not in rids:
            rids.append(rid)
        level = level or lv
    return Conditions(company_ids=cids, company_raw=out.company_raw, role_ids=rids, level=level,
                      topic=out.topic, intent=out.intent, user_profile=out.user_profile)


def build_filters(cond: Conditions, time_range: str, user_filters: Optional[dict] = None) -> dict:
    f = {"company_ids": list(cond.company_ids), "role_ids": list(cond.role_ids), "level": cond.level,
         "time_range": time_range, "topic": cond.topic}
    for k, v in (user_filters or {}).items():
        if v:
            f[k] = v
    return f


def to_where(filters: dict, now: Optional[datetime] = None) -> dict:
    """过滤条件 → 元数据硬过滤（Chroma where 语法）。"""
    w: dict = {}
    days = TIME_DAYS.get(filters.get("time_range") or "all")
    if days:
        w["publish_ts"] = {"$gte": int(((now or datetime.now()) - timedelta(days=days)).timestamp())}
    if filters.get("company_ids"):
        w["company_id"] = {"$in": list(filters["company_ids"])}
    if filters.get("role_ids"):
        w["role_id"] = {"$in": list(filters["role_ids"])}
    if filters.get("level"):
        w["level"] = {"$in": [filters["level"], "未披露"]}
    return w
