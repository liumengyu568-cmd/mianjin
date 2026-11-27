"""测试/演示数据加载：解析 tests/fixtures/*.txt 的简单分段格式。

格式：
    # title     标题一行
    # tags      空格分隔的话题标签
    # body      正文（原样多行）
    # ocr N     第 N 张图的 OCR 行
    # meta      key=value（可选：post_id、publish_time、url）
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from domain.schemas import ChunkResult, OcrLineData, RawPost

FIXTURES = Path(__file__).parent / "fixtures"
POST_IDS = {"kimi_a": "68f30741000000000303a03d", "kimi_b": "6900a1b2000000000b0b0b0b"}
PUBLISH = {"kimi_a": datetime(2025, 10, 18), "kimi_b": datetime(2026, 10, 30)}


def load_fixture(name: str) -> tuple[RawPost, list[OcrLineData]]:
    text = (FIXTURES / f"{name}.txt").read_text(encoding="utf-8")
    sections: dict[str, list[str]] = {}
    cur = None
    for line in text.split("\n"):
        if line.startswith("# ") and line[2:].split()[0] in ("title", "tags", "body", "ocr", "meta"):
            cur = line[2:].strip()
            sections[cur] = []
        elif cur is not None:
            sections[cur].append(line)
    meta = dict(l.split("=", 1) for l in sections.get("meta", []) if "=" in l)
    pid = meta.get("post_id") or POST_IDS.get(name, name)
    pub = datetime.fromisoformat(meta["publish_time"]) if "publish_time" in meta else PUBLISH.get(name)
    body = "\n".join(sections.get("body", [])).strip("\n")
    raw = RawPost(post_id=pid, url=meta.get("url", f"https://www.xiaohongshu.com/explore/{pid}"),
                  title="\n".join(sections.get("title", [])).strip(), body=body,
                  tags=" ".join(sections.get("tags", [])).split(), publish_time=pub)
    ocr: list[OcrLineData] = []
    for key, lines in sections.items():
        if key.startswith("ocr"):
            idx = int(key.split()[1])
            n = 0
            for l in lines:
                if l.strip():
                    ocr.append(OcrLineData(text=l, img_idx=idx, line_no=n, y0=n * 40, y1=n * 40 + 30, x0=10, x1=500))
                    n += 1
    return raw, ocr


def load_chunk_output(name: str) -> str:
    return (FIXTURES / f"{name}.chunk.json").read_text(encoding="utf-8")


def load_chunk_result(name: str) -> ChunkResult:
    return ChunkResult.model_validate(json.loads(load_chunk_output(name)))
