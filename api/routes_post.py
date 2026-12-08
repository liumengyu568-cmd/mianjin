"""GET /post/{post_id}：单个 PostView；GET /image/{post_id}/{idx}：原图（OCR 原文核对）。"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from api.deps import get_deps
from infra.image_paths import resolve_image_path
from skills.rag_backtrack import build_post_view

router = APIRouter()


@router.get("/post/{post_id}")
def get_post(post_id: str):
    d = get_deps()
    if not d.store.get_post(post_id):
        raise HTTPException(404, "post not found")
    return build_post_view(post_id, d.store).model_dump()


@router.get("/image/{post_id}/{idx}")
def get_image(post_id: str, idx: int):
    d = get_deps()
    for im in d.store.get_images(post_id):
        if im.idx == idx and im.path:
            try:
                path = resolve_image_path(im.path)
            except ValueError:
                continue
            if path.is_file():
                return FileResponse(path)
    raise HTTPException(404, "image not found")


@router.get("/stats")
def stats():
    d = get_deps()
    return {"status": d.store.status_counts(), "llm": d.llm is not None,
            "questions_indexed": d.vector.count("questions")}
