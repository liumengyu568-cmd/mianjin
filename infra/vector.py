"""向量库：ChromaDB 本地持久化（参考仓库已用）。另提供 InMemoryVectorStore 供单测。

过滤条件统一使用 Chroma 的 where 语法：{"company_id": {"$in": [...]}, "publish_ts": {"$gte": 0}}。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Protocol

import numpy as np

from infra import settings


class VectorStore(Protocol):
    def upsert(self, collection: str, ids: list[str], embeddings: np.ndarray,
               metadatas: list[dict], documents: list[str]) -> None: ...

    def delete(self, collection: str, where: dict) -> None: ...

    def query(self, collection: str, embedding: np.ndarray, k: int,
              where: Optional[dict] = None) -> list[tuple[str, float, dict]]: ...

    def get(self, collection: str, where: Optional[dict] = None) -> list[tuple[str, dict, str]]: ...

    def count(self, collection: str) -> int: ...


def _to_chroma_where(where: Optional[dict]) -> Optional[dict]:
    if not where:
        return None
    clauses = [{k: v} for k, v in where.items()]
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


class ChromaVectorStore:
    def __init__(self, path: Optional[Path] = None):
        import chromadb
        self.client = chromadb.PersistentClient(path=str(path or settings.chroma_dir()))
        self._cols: dict = {}

    def _col(self, name: str):
        if name not in self._cols:
            self._cols[name] = self.client.get_or_create_collection(name, metadata={"hnsw:space": "cosine"})
        return self._cols[name]

    def upsert(self, collection, ids, embeddings, metadatas, documents):
        if ids:
            self._col(collection).upsert(ids=ids, embeddings=np.asarray(embeddings).tolist(),
                                         metadatas=metadatas, documents=documents)

    def delete(self, collection, where):
        self._col(collection).delete(where=_to_chroma_where(where))

    def query(self, collection, embedding, k, where=None):
        col = self._col(collection)
        n = col.count()
        if n == 0:
            return []
        r = col.query(query_embeddings=[np.asarray(embedding).tolist()], n_results=min(k, n),
                      where=_to_chroma_where(where))
        return [(i, 1 - d, m) for i, d, m in zip(r["ids"][0], r["distances"][0], r["metadatas"][0])]

    def get(self, collection, where=None):
        r = self._col(collection).get(where=_to_chroma_where(where), include=["metadatas", "documents"])
        return list(zip(r["ids"], r["metadatas"], r["documents"]))

    def count(self, collection):
        return self._col(collection).count()


def match_where(meta: dict, where: Optional[dict]) -> bool:
    """Chroma where 子集的纯 Python 实现：$in / $gte / $lte / $eq / $ne / 直接等值。"""
    for key, cond in (where or {}).items():
        v = meta.get(key)
        if isinstance(cond, dict):
            for op, x in cond.items():
                if op == "$in" and v not in x:
                    return False
                if op == "$nin" and v in x:
                    return False
                if op == "$gte" and (v is None or v < x):
                    return False
                if op == "$lte" and (v is None or v > x):
                    return False
                if op == "$eq" and v != x:
                    return False
                if op == "$ne" and v == x:
                    return False
        elif v != cond:
            return False
    return True


class InMemoryVectorStore:
    def __init__(self):
        self.data: dict[str, dict[str, tuple[np.ndarray, dict, str]]] = {}

    def upsert(self, collection, ids, embeddings, metadatas, documents):
        col = self.data.setdefault(collection, {})
        for i, e, m, d in zip(ids, embeddings, metadatas, documents):
            col[i] = (np.asarray(e, dtype=np.float32), m, d)

    def delete(self, collection, where):
        col = self.data.get(collection, {})
        for i in [i for i, (_, m, _) in col.items() if match_where(m, where)]:
            del col[i]

    def query(self, collection, embedding, k, where=None):
        col = self.data.get(collection, {})
        q = np.asarray(embedding, dtype=np.float32)
        scored = [(i, float(np.dot(e, q)), m) for i, (e, m, _) in col.items() if match_where(m, where)]
        return sorted(scored, key=lambda x: -x[1])[:k]

    def get(self, collection, where=None):
        return [(i, m, d) for i, (_, m, d) in self.data.get(collection, {}).items() if match_where(m, where)]

    def count(self, collection):
        return len(self.data.get(collection, {}))
