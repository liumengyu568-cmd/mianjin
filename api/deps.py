"""API 共享依赖：懒加载搜索 Agent 的依赖（模型首次加载较慢）。"""
from __future__ import annotations

import threading

_lock = threading.Lock()
_deps = None


def get_deps():
    global _deps
    with _lock:
        if _deps is None:
            from agents.rag_search_agent import default_deps
            _deps = default_deps()
    return _deps


def set_deps(d) -> None:
    global _deps
    _deps = d
