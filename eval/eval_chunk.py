"""切块评测（§9）：事件边界 F1、题目边界 F1、字段准确率、doc_type 准确率；同时跑「纯规则」基线对比。

金标：eval/gold/chunk/{post_id}.json（ChunkResult 格式，人工填行号；用 scripts/label_tool.py 生成模板）。
预测：数据库 chunk_cache 中当前 pipeline_version 的 LLM 输出。

python eval/eval_chunk.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from domain.schemas import ChunkResult  # noqa: E402
from skills.core_prechunk import rule_chunk  # noqa: E402

GOLD = Path(__file__).parent / "gold" / "chunk"


def _f1(pred: set, gold: set) -> tuple[float, float, float]:
    tp = len(pred & gold)
    p = tp / len(pred) if pred else (1.0 if not gold else 0.0)
    r = tp / len(gold) if gold else 1.0
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def _spans(res: ChunkResult):
    ev = {(e.lines.start, e.lines.end) for e in res.events}
    qs = set()
    for e in res.events:
        for q in e.questions:
            qs.add((q.lines.start, q.lines.end, q.original_no))
    return ev, qs


def compare(pred: ChunkResult, gold: ChunkResult) -> dict:
    pe, pq = _spans(pred)
    ge, gq = _spans(gold)
    field_total = field_ok = 0
    gmap = {(e.lines.start, e.lines.end): e for e in gold.events}
    for e in pred.events:
        g = gmap.get((e.lines.start, e.lines.end))
        if not g:
            continue
        for f in ("company", "round", "outcome"):
            field_total += 1
            field_ok += int((getattr(e, f) or None) == (getattr(g, f) or None))
    return {"event": _f1(pe, ge), "question": _f1(pq, gq), "field": (field_ok, field_total),
            "doc_type": int(pred.doc_type == gold.doc_type)}


def aggregate(rows: list[dict]) -> dict:
    def mean(key, i=2):
        return sum(r[key][i] for r in rows) / len(rows) if rows else 0
    fo = sum(r["field"][0] for r in rows)
    ft = sum(r["field"][1] for r in rows)
    return {"n": len(rows), "event_f1": mean("event"), "question_f1": mean("question"),
            "field_acc": fo / ft if ft else 0, "doc_type_acc": sum(r["doc_type"] for r in rows) / len(rows) if rows else 0}


def run(store, version: str) -> dict:
    llm_rows, rule_rows, missing = [], [], []
    for gp in sorted(GOLD.glob("*.json")):
        gold = ChunkResult.model_validate(json.loads(gp.read_text(encoding="utf-8")))
        pid = gp.stem
        doc = store.get_canonical(pid)
        if not doc:
            missing.append(pid)
            continue
        rule_rows.append(compare(rule_chunk(doc.lines), gold))
        c = store.get_chunk_cache(pid, version)
        if c:
            llm_rows.append(compare(ChunkResult.model_validate_json(c.result_json), gold))
    return {"llm": aggregate(llm_rows), "rule": aggregate(rule_rows), "missing": missing,
            "tokens": store.chunk_token_stats(version)}


if __name__ == "__main__":
    from infra.db import Store
    from infra.settings import policies
    print(json.dumps(run(Store(), policies().pipeline_version), ensure_ascii=False, indent=2))
