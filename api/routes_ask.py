"""两处入口共用持久问答任务。关闭侧栏不取消后台检索。单用户 MVP。"""
import json
import threading
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, field_validator

from api.deps import get_deps
from api.routes_notes import NoteIn, create_note
from agents.rag_search_agent import run
from agents.rag_state import SearchState
from domain.models import AskRecord

router = APIRouter(prefix="/v2")
# 同一进程中的活动任务；服务重启后的未完成记录可重试。
_active = set()
_lock = threading.Lock()

class AskIn(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    selection: NoteIn | None = None
    scope: Literal["all", "company"] = "all"
    time_range: Literal["3m", "6m", "1y", "all"] = "all"

    @field_validator("query")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("请输入问题")
        return value.strip()


def view(record):
    out = record.model_dump()
    out["context"] = json.loads(record.context)
    out["result"] = json.loads(record.result)
    if record.status in ("pending", "running") and record.id not in _active:
        out.update(status="error", error="上次检索已中断，请重试")
    return out


def execute(aid, deps):
    record = deps.store.get_ask(aid)
    result = {}
    def emit(event, **data):
        if event == "baking":
            record.step = data["step"]
        elif event == "posts_ready":
            result.update(data)
        elif event == "done":
            result.update({k: v for k, v in data.items() if k != "trace"})
            record.status = "empty" if data.get("empty") else "done"
        elif event == "error":
            record.status, record.error = "error", "总结生成失败；已找到的原文仍可查看，请稍后重试。"
        record.result = json.dumps(result, ensure_ascii=False)
        deps.store.save_ask(record)
    try:
        record.status = "running"
        deps.store.save_ask(record)
        context = json.loads(record.context)
        filters = {"company_ids": [context["company_id"]]} if record.scope == "company" else {}
        run(SearchState(query=record.query, time_range=record.time_range,
                        context=context, user_filters=filters), emit, deps)
        if record.status == "running":
            raise RuntimeError("检索未返回结果，请重试")
    except Exception:
        record.status, record.error = "error", "查找失败，请稍后重试；问题已保存。"
        deps.store.save_ask(record)
    finally:
        with _lock:
            _active.discard(aid)


def launch(record, deps):
    with _lock:
        if record.id in _active:
            return
        _active.add(record.id)
    threading.Thread(target=execute, args=(record.id, deps), daemon=True).start()


@router.post("/asks")
def create_ask(req: AskIn):
    deps = get_deps()
    context, note_id = {}, None
    if req.scope == "company" and not req.selection:
        raise HTTPException(400, "当前公司范围需要原文来源")
    if req.selection:
        # 先校验来源公司，防止错误 UI id 被用于硬过滤。
        post = deps.store.get_post(req.selection.postId)
        if not post:
            raise HTTPException(404, "帖子不存在")
        events = deps.store.get_events(post.post_id)
        cid = events[0].company_id if events else None
        if req.scope == "company" and not cid:
            raise HTTPException(400, "来源公司未知，请使用全部面经")
        note = create_note(req.selection)
        note_id = note["id"]
        context = {"quote": note["quote"], "post_id": note["postId"], "qid": note["qid"],
                   "block": note["block"], "company_id": cid,
                   "companyId": note["companyId"], "title": post.title,
                   "role": events[0].role_id if events else None}
    record = AskRecord(id=uuid.uuid4().hex, query=req.query, note_id=note_id,
                       context=json.dumps(context, ensure_ascii=False), scope=req.scope,
                       time_range=req.time_range, created_at=datetime.now())
    deps.store.save_ask(record)
    launch(record, deps)
    return view(record)


@router.get("/asks")
def list_asks():
    return [view(r) for r in get_deps().store.asks()]


@router.get("/asks/{aid}")
def get_ask(aid: str):
    record = get_deps().store.get_ask(aid)
    if not record:
        raise HTTPException(404, "提问不存在")
    return view(record)


@router.post("/asks/{aid}/retry")
def retry(aid: str):
    deps = get_deps()
    with _lock:
        record = deps.store.get_ask(aid)
        if not record:
            raise HTTPException(404, "提问不存在")
        if aid in _active:
            return view(record)
        record.status, record.error, record.result = "pending", "", "{}"
        deps.store.save_ask(record)
        _active.add(aid)
    threading.Thread(target=execute, args=(aid, deps), daemon=True).start()
    return view(record)
