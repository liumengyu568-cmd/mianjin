"""读者在面经库里删掉不喜欢的帖子（单用户 MVP）。

删除只是不再展示：帖子、原文、索引都留在库里，可随时恢复；抓取去重照旧，不会被重新抓回来。

POST /api/v2/posts/{id}/hide      从面经库删除
POST /api/v2/posts/{id}/restore   恢复
GET  /api/v2/posts/hidden         已删除的帖子
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from api.deps import get_deps

router = APIRouter(prefix="/v2")


@router.post("/posts/{post_id}/hide")
def hide(post_id: str):
    store = get_deps().store
    post = store.get_post(post_id)
    if not post:
        raise HTTPException(404, "帖子不存在")
    store.hide_post(post_id)
    return {"ok": True, "id": post_id, "title": post.title}


@router.post("/posts/{post_id}/restore")
def restore(post_id: str):
    if not get_deps().store.unhide_post(post_id):
        raise HTTPException(404, "这篇没有被删除")
    return {"ok": True, "id": post_id}


@router.get("/posts/hidden")
def hidden():
    store = get_deps().store
    out = []
    for pid, at in sorted(store.hidden_posts().items(), key=lambda x: x[1], reverse=True):
        post = store.get_post(pid)
        out.append({"id": pid, "title": post.title if post else pid, "hiddenAt": at})
    return out
