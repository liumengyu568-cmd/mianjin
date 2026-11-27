"""生成评测（§9）：结论出处覆盖率、引号逐字率（目标 100%）、cite_check 删除率；以及全库保真自检。

python eval/eval_answer.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from domain.fidelity import extract_quotes, is_verbatim  # noqa: E402

QUERIES = Path(__file__).parent / "gold" / "queries.json"


def fidelity_check(store) -> dict:
    """每个问题的 text 与规范原文逐字比对。"""
    total = ok = 0
    bad = []
    docs = {}
    for q in store.get_questions():
        doc = docs.setdefault(q.post_id, store.get_canonical(q.post_id))
        total += 1
        if doc and is_verbatim(q.text, "\n".join(doc.lines[q.line_start:q.line_end + 1])):
            ok += 1
        else:
            bad.append(q.qid)
    return {"questions": total, "verbatim_rate": ok / total if total else 1.0, "bad": bad[:20]}


def run(deps) -> dict:
    from agents.rag_search_agent import run as agent_run
    from agents.rag_state import SearchState
    from skills.rag_answer import allowed_questions
    items = json.loads(QUERIES.read_text(encoding="utf-8")) if QUERIES.exists() else []
    blocks = cited = quotes = quotes_ok = removed = before = 0
    for it in items:
        st = agent_run(SearchState(query=it["query"], time_range=it.get("time_range", "all")), lambda *a, **k: None, deps)
        if not st.answer:
            continue
        allowed = allowed_questions(st.posts, deps.policies.answer.max_posts_in_context)
        rm = sum(len(s.data.get("removed", [])) for s in st.trace.spans if s.step == "cite_check_removed")
        removed += rm
        before += len(st.answer.blocks) + rm
        for b in st.answer.blocks:
            blocks += 1
            cited += int(bool(b.citations) and all(c.qid in allowed for c in b.citations))
            srcs = [allowed[c.qid]["text"] for c in b.citations if c.qid in allowed]
            for qt in extract_quotes(b.text) + [c.quote for c in b.citations if c.quote]:
                quotes += 1
                quotes_ok += int(any(is_verbatim(qt, s) for s in srcs))
    return {"queries": len(items), "blocks": blocks,
            "citation_coverage": cited / blocks if blocks else None,
            "quote_verbatim_rate": quotes_ok / quotes if quotes else None,
            "cite_check_removal_rate": removed / before if before else None,
            "fidelity": fidelity_check(deps.store)}


if __name__ == "__main__":
    from agents.rag_search_agent import default_deps
    print(json.dumps(run(default_deps()), ensure_ascii=False, indent=2))
