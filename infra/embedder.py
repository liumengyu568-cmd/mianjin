"""Embedding：gte-small-chinese（ModelScope 下载，复用参考仓库 indexer._get_embedder）。

离线/测试回退：HashEmbedder（字符 n-gram 哈希），零依赖、确定性。
"""
from __future__ import annotations

import hashlib
import logging
from typing import Protocol

import numpy as np

from infra import settings

log = logging.getLogger(__name__)


class Embedder(Protocol):
    dim: int

    def encode(self, texts: list[str]) -> np.ndarray: ...


def _normalize(m: np.ndarray) -> np.ndarray:
    n = np.linalg.norm(m, axis=1, keepdims=True)
    n[n == 0] = 1
    return m / n


class HashEmbedder:
    """字符 1/2/3-gram 哈希到固定维度，L2 归一化。只用于测试和无模型环境。"""

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _vec(self, t: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        t = "".join(t.lower().split())
        for n in (1, 2, 3):
            for i in range(len(t) - n + 1):
                h = int(hashlib.md5(t[i:i + n].encode()).hexdigest()[:8], 16)
                v[h % self.dim] += 1.0 if n > 1 else 0.3
        return v

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return _normalize(np.stack([self._vec(t) for t in texts]))


class GteEmbedder:
    MODEL = "iic/nlp_gte_sentence-embedding_chinese-small"

    def __init__(self):
        from modelscope import snapshot_download
        from sentence_transformers import SentenceTransformer
        log.info("加载 embedding 模型 %s（首次会下载）", self.MODEL)
        self.model = SentenceTransformer(snapshot_download(self.MODEL, revision="master"))
        self.dim = self.model.get_sentence_embedding_dimension()

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.asarray(self.model.encode(texts, normalize_embeddings=True, batch_size=32,
                                            show_progress_bar=False), dtype=np.float32)


_default = None


def get_embedder() -> Embedder:
    global _default
    if _default is None:
        if settings.use_local_models():
            try:
                _default = GteEmbedder()
            except Exception as e:  # pragma: no cover
                log.warning("gte 模型不可用，回退 HashEmbedder：%s", e)
                _default = HashEmbedder()
        else:
            _default = HashEmbedder()
    return _default
