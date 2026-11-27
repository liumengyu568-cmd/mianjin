"""④ 第 3 步：元数据硬过滤 + 向量/BM25 混合检索 + RRF 融合 + bge 重排（§7.3）。

查询只有公司/岗位、没有具体话题时（如「Kimi AI 产品面经」），跳过语义检索，
直接按过滤条件取全部题目，按发布时间倒序。
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from domain.policies import RetrievePolicy
from domain.schemas import QuestionHit
from infra.vector import match_where

Q_COL = "questions"


def rrf(rank_lists: list[list[str]], k: int = 60) -> list[tuple[str, float]]:
    """Reciprocal Rank Fusion（沿用参考仓库 k=60）。"""
    score: dict[str, float] = {}
    for ranks in rank_lists:
        for r, _id in enumerate(ranks):
            score[_id] = score.get(_id, 0.0) + 1.0 / (k + r + 1)
    return sorted(score.items(), key=lambda x: -x[1])


def retrieve(query: str, where: dict, vector, bm25, reranker, emb, policy: RetrievePolicy = RetrievePolicy(),
             browse: bool = False) -> list[QuestionHit]:
    if browse:
        rows = vector.get(Q_COL, where)
        rows.sort(key=lambda r: -(r[1].get("publish_ts") or 0))
        return [QuestionHit(qid=i, post_id=m["post_id"], event_id=m["event_id"], score=0.0, text=d)
                for i, m, d in rows]

    vhits = vector.query(Q_COL, emb.encode([query])[0], policy.k, where)
    bhits = bm25.search(query, policy.k, lambda m: match_where(m, where)) if bm25 else []
    bm_ids = {i for i, _ in bhits}
    vec_ok = [i for i, s, _ in vhits if s >= policy.min_vector_sim or i in bm_ids]
    fused = rrf([vec_ok, [i for i, _ in bhits]], policy.rrf_k)
    metas = {i: m for i, _, m in vhits}
    texts = {}
    if bm25:
        texts.update(bm25.texts)
        metas.update({i: m for i, m in zip(bm25.ids, bm25.metas)})
    top = [(i, s) for i, s in fused[:policy.rerank_top] if i in metas]
    if not top:
        return []
    docs = [texts.get(i, "") for i, _ in top]
    scores = reranker.score(query, docs)
    real_reranker = type(reranker).__name__ != "NoopReranker" and not getattr(reranker, "is_noop", False)
    ranked = sorted(zip(top, scores), key=lambda x: -x[1])
    out = []
    for (i, _), s in ranked:
        if real_reranker and s < policy.min_rerank_score:
            continue
        m = metas[i]
        out.append(QuestionHit(qid=i, post_id=m["post_id"], event_id=m["event_id"], score=float(s), text=texts.get(i, "")))
    return out
