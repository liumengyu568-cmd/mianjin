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


_queue = None
_qlock = threading.Lock()


def get_queue():
    """抓取队列单例：服务启动时创建并启动后台 worker。"""
    global _queue
    if _queue is None:
        d = get_deps()
        with _qlock:
            if _queue is None:
                from agents.scrape_queue import ScrapeQueue
                from api.routes_admin import run_build
                from infra.ocr import ocr_image
                _queue = ScrapeQueue(d.store, d.policies, build_fn=lambda mode, log: run_build(mode, log),
                                     ocr_fn=ocr_image, llm=d.llm)
    return _queue
