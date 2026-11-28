"""FastAPI 入口：python scripts/run_server.py → http://localhost:8000

页面：
  /         新前端（水彩手写版，web/index.html）
  /admin    测试控制台
  /legacy   旧版搜索页（对照用）
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api import routes_admin, routes_post, routes_search, routes_v2
from infra.settings import ROOT

app = FastAPI(title="面筋")
app.include_router(routes_search.router, prefix="/api")
app.include_router(routes_post.router, prefix="/api")
app.include_router(routes_admin.router, prefix="/api")
app.include_router(routes_v2.router, prefix="/api")
WEB = ROOT / "web"
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.on_event("startup")
def _start_queue():
    import os
    if os.getenv("MIANJIN_NO_QUEUE") != "1":
        from api.deps import get_queue
        get_queue().start()


@app.get("/admin")
def admin():
    return FileResponse(WEB / "admin.html")


@app.get("/legacy")
def legacy():
    return FileResponse(WEB / "legacy" / "index.html")


# 新前端用相对路径引用 styles.css / js/ / assets/ / fonts/，所以整个 web/ 挂在根路径；
# 放在最后注册，/api、/admin 等路由优先匹配。
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
