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


_follow = None


def get_follow():
    """关注公司服务单例：挂到抓取队列上（进度判断、每日补烤）。"""
    global _follow
    if _follow is None:
        d = get_deps()
        q = get_queue()
        with _qlock:
            if _follow is None:
                from agents.follow import FollowService
                from api.content import load_catalog
                _follow = FollowService(d.store, d.normalizer, d.llm, q, builtin=load_catalog())
                q.follow = _follow
    return _follow
