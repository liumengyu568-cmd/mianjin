"""重排：bge-reranker-v2-m3（复用参考仓库 kb_agent/reranker.py：ModelScope 下载 + CrossEncoder）。"""
from __future__ import annotations

import logging
from typing import Protocol

from infra import settings

log = logging.getLogger(__name__)


class Reranker(Protocol):
    def score(self, query: str, docs: list[str]) -> list[float]: ...


class NoopReranker:
    """保持原顺序（分数递减），用于测试与无模型环境。"""

    def score(self, query: str, docs: list[str]) -> list[float]:
        return [float(len(docs) - i) for i in range(len(docs))]


class BgeReranker:
    MODEL = "BAAI/bge-reranker-v2-m3"

    def __init__(self):
        from modelscope import snapshot_download
        from sentence_transformers import CrossEncoder
        log.info("加载重排模型 %s（首次会下载 ~2GB）", self.MODEL)
        self.model = CrossEncoder(snapshot_download(self.MODEL, revision="master"))

    def score(self, query: str, docs: list[str]) -> list[float]:
        if not docs:
            return []
        s = self.model.predict([[query, d] for d in docs], show_progress_bar=False)
        return [float(x) for x in (s.tolist() if hasattr(s, "tolist") else [s])]


class LazyBgeReranker:
    """第一次真正重排时才加载 bge（约 2GB），避免只用抓取/入库功能时也触发下载。"""

    def __init__(self):
        self._impl: Reranker | None = None

    def score(self, query: str, docs: list[str]) -> list[float]:
        if self._impl is None:
            try:
                self._impl = BgeReranker()
            except Exception as e:  # pragma: no cover
                log.warning("reranker 不可用，跳过重排：%s", e)
                self._impl = NoopReranker()
        return self._impl.score(query, docs)

    @property
    def is_noop(self) -> bool:
        return isinstance(self._impl, NoopReranker)


_default = None


def get_reranker() -> Reranker:
    global _default
    if _default is None:
        _default = LazyBgeReranker() if settings.use_local_models() else NoopReranker()
    return _default
