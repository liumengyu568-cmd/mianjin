"""检索评测（§9）：Recall@10、MRR。

金标：eval/gold/queries.json：[{"query": "...", "time_range": "all", "relevant_qids": ["..."]}]
只跑到第 4 步（不生成），按帖子排序展开题目顺序计算。

python eval/eval_retrieval.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

QUERIES = Path(__file__).parent / "gold" / "queries.json"


def ranked_qids(state) -> list[str]:
    """命中题按检索分数顺序；浏览模式下按帖子顺序。"""
    return [h.qid for h in state.hits]


def run(deps, k: int = 10) -> dict:
    from agents.rag_search_agent import _search_once
    from agents.rag_state import SearchState
    from skills.rag_understand import build_filters, understand
    if not QUERIES.exists():
        return {"n": 0}
    items = json.loads(QUERIES.read_text(encoding="utf-8"))
    recalls, rrs, rows = [], [], []
    for it in items:
        st = SearchState(query=it["query"], time_range=it.get("time_range", "all"))
        st.conditions = understand(st.query, deps.llm, deps.normalizer, deps.understand_prompt)
        st.filters = build_filters(st.conditions, st.time_range)
        _search_once(st, deps)
        ranked = ranked_qids(st)
        rel = set(it["relevant_qids"])
        top = ranked[:k]
        rec = len(rel & set(top)) / len(rel) if rel else 1.0
        rr = next((1 / (i + 1) for i, q in enumerate(ranked) if q in rel), 0.0)
        recalls.append(rec)
        rrs.append(rr)
        rows.append({"query": it["query"], f"recall@{k}": round(rec, 3), "rr": round(rr, 3)})
    n = len(items)
    return {"n": n, f"recall@{k}": sum(recalls) / n if n else 0, "mrr": sum(rrs) / n if n else 0, "rows": rows}


if __name__ == "__main__":
    from agents.rag_search_agent import default_deps
    print(json.dumps(run(default_deps()), ensure_ascii=False, indent=2))
