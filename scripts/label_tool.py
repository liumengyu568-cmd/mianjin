"""金标标注辅助（§9）：打印带行号的规范原文，并生成可编辑的金标 JSON 模板（以纯规则切块为初稿）。

python scripts/label_tool.py --sample 30          # 随机抽 30 篇已生成规范原文的帖子
python scripts/label_tool.py --post 68f30741...   # 指定帖子

人工打开 eval/gold/chunk/{post_id}.json 修正行号与字段；标注规范以两篇 Kimi 样例为准。
"""
import argparse
import random

import _bootstrap  # noqa: F401

from domain.models import PostStatus
from eval.eval_chunk import GOLD
from infra.db import Store
from skills.core_prechunk import rule_chunk


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--post", action="append", default=[])
    ap.add_argument("--sample", type=int, default=0)
    ap.add_argument("--overwrite", action="store_true")
    a = ap.parse_args()
    store = Store()
    ids = list(a.post)
    if a.sample:
        pool = [p.post_id for p in store.all_posts() if p.status not in (PostStatus.SCRAPED, PostStatus.OCR_DONE)]
        ids += random.sample(pool, min(a.sample, len(pool)))
    GOLD.mkdir(parents=True, exist_ok=True)
    for pid in ids:
        doc = store.get_canonical(pid)
        if not doc:
            print(f"跳过 {pid}：没有规范原文")
            continue
        out = GOLD / f"{pid}.json"
        txt = GOLD / f"{pid}.lines.txt"
        txt.write_text("\n".join(f"[L{i}] {l}" for i, l in enumerate(doc.lines)), encoding="utf-8")
        if out.exists() and not a.overwrite:
            print(f"已存在 {out}（加 --overwrite 覆盖）")
            continue
        out.write_text(rule_chunk(doc.lines).model_dump_json(indent=2), encoding="utf-8")
        print(f"已生成 {out} 与 {txt}")


if __name__ == "__main__":
    main()
