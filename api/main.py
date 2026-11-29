"""面筋服务：python scripts/run_server.py → http://127.0.0.1:8000

  /          面筋主页（水彩手写版前端，web/）；右下角有一个不显眼的「控制台」入口
  /admin     测试控制台（admin_web/：抓取队列、查看结果、归库、人工通过、预筛效果）
  /legacy    旧版搜索页（对照用）
"""
from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api import routes_admin, routes_post, routes_search, routes_v2
from infra.settings import ROOT

app = FastAPI(title="面筋")
app.include_router(routes_search.router, prefix="/api")
app.include_router(routes_post.router, prefix="/api")
app.include_router(routes_v2.router, prefix="/api")
app.include_router(routes_admin.router, prefix="/api")


@app.middleware("http")
async def _no_stale_assets(request, call_next):
    """页面与 JS/CSS 每次都向服务器确认是否有更新（ETag 未变时返回 304，不重复下载），
    避免前端改版后浏览器还在用缓存里的旧模块。"""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


WEB = ROOT / "web"
ADMIN_WEB = ROOT / "admin_web"
app.mount("/static", StaticFiles(directory=WEB), name="static")
app.mount("/admin-static", StaticFiles(directory=ADMIN_WEB), name="admin-static")


@app.on_event("startup")
def _start_queue():
    if os.getenv("MIANJIN_NO_QUEUE") != "1":
        from api.deps import get_queue
        get_queue().start()


@app.get("/admin")
def admin():
    return FileResponse(ADMIN_WEB / "index.html")


@app.get("/legacy")
def legacy():
    return FileResponse(WEB / "legacy" / "index.html")


# 新前端用相对路径引用 styles.css / js/ / assets/ / fonts/，所以整个 web/ 挂在根路径；
# 放在最后注册，/api、/admin 等路由优先匹配。
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
