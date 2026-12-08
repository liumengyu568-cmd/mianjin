"""④ 搜索 Agent：受控状态机（§7.2）。流程节点和回环上限写死，LLM 只在「理解」「生成」两个节点工作。

1 理解查询 → 2 抽取条件 → 3 检索 → 4 回溯 → 5 证据判断 ─(不够，最多 2 轮)→ 6 放宽 → 3 …
                                                     └(够/太宽)→ 7 生成 → 出处校验 → 输出
设计要点：原文页结果（第 4 步）在生成之前就推给前端；总结失败不影响原文页。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Callable, Optional

from agents.rag_state import SearchState
from domain.policies import Policies
from infra import settings
from infra.bm25 import BM25Index
from skills import rag_answer, rag_backtrack, rag_cite_check, rag_judge, rag_refine, rag_relax, rag_retrieve
from skills.core_normalizer import Normalizer
from skills.rag_understand import build_filters, to_where, understand

log = logging.getLogger(__name__)
Emit = Callable[..., None]


@dataclass
class Deps:
    store: object
    vector: object
    emb: object
    reranker: object
    normalizer: Normalizer
    policies: Policies
    llm: Optional[object] = None
    understand_prompt: str = ""
    answer_prompt: str = ""
    _bm25: Optional[BM25Index] = field(default=None, repr=False)
    _bm25_n: int = -1

    def bm25(self) -> BM25Index:
        n = self.vector.count(rag_retrieve.Q_COL)
        if self._bm25 is None or n != self._bm25_n:
            self._bm25 = BM25Index([(i, d, m) for i, m, d in self.vector.get(rag_retrieve.Q_COL)])
            self._bm25_n = n
        return self._bm25


def default_deps() -> Deps:
    from infra.db import Store
    from infra.embedder import get_embedder
    from infra.llm import get_llm
    from infra.reranker import get_reranker
    from infra.vector import ChromaVectorStore
    return Deps(store=Store(), vector=ChromaVectorStore(), emb=get_embedder(), reranker=get_reranker(),
                normalizer=Normalizer(settings.aliases(), settings.data_dir() / "unknown_aliases.log"),
                policies=settings.policies(), llm=get_llm(),
                understand_prompt=settings.prompt("understand_v1.md"), answer_prompt=settings.prompt("answer_v1.md"))


def load_profiles(state: SearchState, d: Deps) -> list[dict]:
    cids = set(state.filters.get("company_ids") or [])
    rids = set(r for r in state.filters.get("role_ids") or [] if r)
    out = []
    for p in d.store.all_profiles():
        if (cids and p.company_id not in cids) or (rids and p.role_id not in rids):
            continue
        if not cids and not rids:
            continue
        tops = []
        for t in json.loads(p.top_clusters)[:10]:
            c = next((c for c in d.store.all_clusters() if c.cluster_id == t["cluster_id"]), None)
            q = d.store.get_question(c.representative_qid) if c else None
            tops.append({"count": t["count"], "代表题": q.text if q else ""})
        out.append({"公司": d.normalizer.company_name(p.company_id), "岗位": d.normalizer.role_name(p.role_id),
                    "帖子数": p.n_posts, "已offer": p.n_offer, "未通过": p.n_fail,
                    "轮次分布": json.loads(p.rounds), "各轮时长": json.loads(p.durations), "高频题簇": tops})
    return out


def _search_once(state: SearchState, d: Deps) -> None:
    where = to_where(state.filters)
    browse = not state.filters.get("topic") and bool(state.filters.get("company_ids") or state.filters.get("role_ids"))
    q = state.filters.get("topic") or state.query
    with state.trace.span("retrieve", round=state.round, browse=browse, where=where):
        state.hits = rag_retrieve.retrieve(q, where, d.vector, None if browse else d.bm25(), d.reranker, d.emb,
                                           d.policies.retrieve, browse=browse)
    with state.trace.span("backtrack"):
        state.posts = rag_backtrack.backtrack(state.hits, d.store)


def run(state: SearchState, emit: Emit, d: Deps) -> SearchState:
    pol = d.policies
    emit("baking", step="理解问题")
    with state.trace.span("understand"):
        state.conditions = understand(state.query, d.llm, d.normalizer, d.understand_prompt, state.trace)
    if state.context:
        # 来源公司不参与条件抽取；仅补充主题，用于理解“这道题”等指代。
        contextual = understand(state.query + "\n参考摘录：" + state.context.get("quote", ""),
                                d.llm, d.normalizer, d.understand_prompt, state.trace)
        state.conditions.topic = contextual.topic or state.context.get("quote")
    state.filters = build_filters(state.conditions, state.time_range, state.user_filters)

    while True:
        emit("baking", step="检索面经" if state.round == 0 else "放宽条件重新检索")
        _search_once(state, d)
        has_company = bool(state.filters.get("company_ids"))
        can = state.round < pol.max_relax and rag_relax.can_relax(state.filters, d.normalizer, pol.relax)
        state.verdict = rag_judge.judge(len(state.posts), has_company, can, pol.judge)
        if state.verdict != "insufficient" or not can:
            break
        step = rag_relax.relax(state.filters, len(state.posts), d.normalizer, pol.relax)
        if step is None:
            break
        state.filters = step.filters
        state.relaxed.append(step.name)
        state.relax_log.append(step.description)
        state.round += 1
    if not state.posts:
        state.verdict = "empty"

    emit("posts_ready", posts=[p.model_dump() for p in state.posts], relax_log=state.relax_log,
         conditions=state.conditions.model_dump(), verdict=state.verdict)
    if state.verdict == "empty":
        emit("done", empty=True, answer=None, relax_log=state.relax_log)
        return state

    emit("baking", step="整理总结")
    allowed = rag_answer.allowed_questions(state.posts, pol.answer.max_posts_in_context)
    profiles = load_profiles(state, d)
    c = state.conditions

    def gen(errors=None):
        return rag_answer.answer(state.query + ("\n阅读背景（只用于理解指代，不是检索证据）：" + json.dumps(state.context, ensure_ascii=False) if state.context else ""), c.intent, c.user_profile, state.posts, profiles, d.llm,
                                 d.answer_prompt, pol.judge.min_posts, pol.answer.max_posts_in_context,
                                 errors, state.trace)
    try:
        with state.trace.span("answer"):
            state.answer = gen()
        with state.trace.span("cite_check"):
            state.answer = rag_cite_check.cite_check(state.answer, allowed, gen if d.llm else None, state.trace)
    except Exception as e:
        log.exception("生成总结失败")
        emit("error", message=f"总结生成失败：{e}（帖子原文页不受影响）")
        return state
    if state.verdict == "too_broad":
        state.refine_actions = rag_refine.refine(state.posts, d.normalizer)
        state.answer.refine_suggestions = [a["label"] for a in state.refine_actions]
    emit("done", empty=False, answer=state.answer.model_dump(), relax_log=state.relax_log,
         refine_actions=state.refine_actions, labels={q: v["label"] for q, v in allowed.items()},
         trace=state.trace.to_dict())
    try:
        state.trace.dump(settings.data_dir() / "traces" / "search.jsonl")
    except Exception:
        pass
    return state
