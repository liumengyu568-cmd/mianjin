"""测试控制台服务（与用户端分开端口）：python scripts/run_admin.py → http://127.0.0.1:8001

抓取队列的后台 worker 只在这个进程里运行，用户端服务不会启动抓取。
两个服务共用同一个数据目录（data/mianjin.db、data/chroma）。
"""
from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api import routes_admin, routes_post
from infra.settings import ROOT

app = FastAPI(title="面筋 · 测试控制台")
app.include_router(routes_admin.router, prefix="/api")
app.include_router(routes_post.router, prefix="/api")     # 帖子详情里的原图
ADMIN_WEB = ROOT / "admin_web"
app.mount("/static", StaticFiles(directory=ADMIN_WEB), name="static")


@app.on_event("startup")
def _start_queue():
    if os.getenv("MIANJIN_NO_QUEUE") != "1":
        from api.deps import get_queue
        get_queue().start()


@app.get("/")
def index():
    return FileResponse(ADMIN_WEB / "index.html")


@app.get("/admin")
def admin_alias():
    return FileResponse(ADMIN_WEB / "index.html")
