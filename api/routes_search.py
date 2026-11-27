"""POST /search → SSE：baking / posts_ready / done / error（§8.1）。"""
from __future__ import annotations

import asyncio
import json
import threading
from typing import Literal, Optional

from fastapi import APIRouter
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from agents.rag_search_agent import run
from agents.rag_state import SearchState
from api.deps import get_deps

router = APIRouter()


class SearchReq(BaseModel):
    query: str
    time_range: Literal["3m", "6m", "1y", "all"] = "6m"
    filters: Optional[dict] = None


@router.post("/search")
async def search(req: SearchReq):
    loop = asyncio.get_running_loop()
    q: asyncio.Queue = asyncio.Queue()

    def emit(event: str, **data):
        loop.call_soon_threadsafe(q.put_nowait, (event, data))

    def worker():
        try:
            emit("baking", step="准备烤箱")
            deps = get_deps()
            run(SearchState(query=req.query, time_range=req.time_range, user_filters=req.filters or {}), emit, deps)
        except Exception as e:  # noqa: BLE001
            emit("error", message=f"{type(e).__name__}: {e}")
        finally:
            loop.call_soon_threadsafe(q.put_nowait, None)

    threading.Thread(target=worker, daemon=True).start()

    async def gen():
        while True:
            item = await q.get()
            if item is None:
                break
            ev, data = item
            yield {"event": ev, "data": json.dumps(data, ensure_ascii=False, default=str)}

    return EventSourceResponse(gen())
