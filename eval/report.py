"""一键产出一页指标表（作品集用）：eval/reports/metrics.md

python eval/report.py
"""
from __future__ import annotations

import json
import statistics
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from eval import eval_answer, eval_chunk, eval_retrieval  # noqa: E402

OUT = Path(__file__).parent / "reports" / "metrics.md"


def _pct(x):
    return "—" if x is None else f"{x * 100:.1f}%"


def perf(data_dir: Path) -> dict:
    p = data_dir / "traces" / "search.jsonl"
    if not p.exists():
        return {}
    rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    tot = [r["total_ms"] for r in rows]
    tok = [r["tokens"]["prompt"] + r["tokens"]["completion"] for r in rows]
    return {"n": len(rows), "p50_ms": statistics.median(tot) if tot else 0,
            "max_ms": max(tot) if tot else 0, "avg_tokens": sum(tok) / len(tok) if tok else 0}


def main():
    from agents.rag_search_agent import default_deps
    from infra.settings import data_dir
    d = default_deps()
    ver = d.policies.pipeline_version
    ch = eval_chunk.run(d.store, ver)
    rt = eval_retrieval.run(d)
    an = eval_answer.run(d)
    pf = perf(data_dir())
    lines = [f"# 面筋 · 评测指标（{datetime.now():%Y-%m-%d}）", "",
             f"数据：{d.store.status_counts()}；pipeline_version={ver}", "",
             "| 维度 | 指标 | 规则+LLM | 纯规则基线 |", "| --- | --- | --- | --- |",
             f"| 切块 | 事件边界 F1（{ch['llm']['n']} 篇金标） | {_pct(ch['llm']['event_f1'])} | {_pct(ch['rule']['event_f1'])} |",
             f"| 切块 | 题目边界 F1 | {_pct(ch['llm']['question_f1'])} | {_pct(ch['rule']['question_f1'])} |",
             f"| 切块 | 字段准确率（公司/轮次/结果） | {_pct(ch['llm']['field_acc'])} | {_pct(ch['rule']['field_acc'])} |",
             f"| 切块 | doc_type 准确率 | {_pct(ch['llm']['doc_type_acc'])} | {_pct(ch['rule']['doc_type_acc'])} |",
             f"| 切块 | 单篇平均 token（输入/输出） | {ch['tokens']['avg_prompt']:.0f} / {ch['tokens']['avg_completion']:.0f} | 0 |",
             "", "| 维度 | 指标 | 数值 |", "| --- | --- | --- |",
             f"| 原文保真 | 问题原文逐字一致率（{an['fidelity']['questions']} 题） | {_pct(an['fidelity']['verbatim_rate'])} |",
             f"| 检索 | Recall@10（{rt.get('n', 0)} 条查询） | {_pct(rt.get('recall@10'))} |",
             f"| 检索 | MRR | {rt.get('mrr', 0):.3f} |" if rt.get("n") else "| 检索 | MRR | — |",
             f"| 总结可信 | 结论出处覆盖率 | {_pct(an['citation_coverage'])} |",
             f"| 总结可信 | 引号逐字率 | {_pct(an['quote_verbatim_rate'])} |",
             f"| 总结可信 | cite_check 删除率 | {_pct(an['cite_check_removal_rate'])} |",
             f"| 体验 | 端到端耗时 P50 / 最大（{pf.get('n', 0)} 次搜索） | {pf.get('p50_ms', 0):.0f} ms / {pf.get('max_ms', 0):.0f} ms |",
             f"| 成本 | 每次搜索平均 token | {pf.get('avg_tokens', 0):.0f} |"]
    if ch["missing"]:
        lines += ["", f"注：{len(ch['missing'])} 篇金标帖子不在库中：{', '.join(ch['missing'][:5])}"]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n已写入 {OUT}")


if __name__ == "__main__":
    main()
