"""关键词检索：rank_bm25 + jieba。与 questions collection 同源，启动时从 SQLite 构建到内存。"""
from __future__ import annotations

import logging
import re
from typing import Callable, Optional

import jieba
from rank_bm25 import BM25Okapi

jieba.setLogLevel(logging.WARNING)
_PUNCT = re.compile(r"^[\W_]+$", re.U)


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in jieba.lcut(text or "") if t.strip() and not _PUNCT.match(t)]


class BM25Index:
    def __init__(self, docs: list[tuple[str, str, dict]]):
        """docs: [(id, text, metadata)]"""
        self.ids = [d[0] for d in docs]
        self.metas = [d[2] for d in docs]
        self.texts = {d[0]: d[1] for d in docs}
        corpus = [tokenize(d[1]) or ["∅"] for d in docs]
        self.bm25 = BM25Okapi(corpus) if corpus else None

    def search(self, query: str, k: int, filt: Optional[Callable[[dict], bool]] = None) -> list[tuple[str, float]]:
        if not self.bm25:
            return []
        scores = self.bm25.get_scores(tokenize(query))
        cand = [(self.ids[i], float(s)) for i, s in enumerate(scores)
                if s > 0 and (filt is None or filt(self.metas[i]))]
        return sorted(cand, key=lambda x: -x[1])[:k]
