"""面筋服务：python scripts/run_server.py → http://127.0.0.1:8000

  /          面筋主页（杂志风格前端，web/index.template.html；每次请求注入库里的最新面经）
  /admin     测试控制台（admin_web/：抓取队列、查看结果、归库、人工通过、预筛效果）
  /v3/       上一版前端（水彩手写版，web_v3/，对照用）
  /legacy    最早的搜索页（对照用）

前端更新流程：拿到前端 Agent 的新版单文件 HTML → python scripts/import_frontend.py <文件> → 刷新页面。
"""
from __future__ import annotations

import os

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from api import routes_jam, routes_ask, routes_admin, routes_follow, routes_library, routes_notes, routes_post, routes_search, routes_v2
from api.content import build_content, load_assets, render_index
from api.deps import get_deps
from infra.settings import ROOT

app = FastAPI(title="面筋")
app.include_router(routes_jam.router, prefix="/api")
app.include_router(routes_ask.router, prefix="/api")
app.include_router(routes_search.router, prefix="/api")
app.include_router(routes_post.router, prefix="/api")
app.include_router(routes_v2.router, prefix="/api")
app.include_router(routes_admin.router, prefix="/api")
app.include_router(routes_follow.router, prefix="/api")
app.include_router(routes_notes.router, prefix="/api")
app.include_router(routes_library.router, prefix="/api")


@app.middleware("http")
async def _no_stale_assets(request, call_next):
    """页面与 JS/CSS 每次都向服务器确认是否有更新（ETag 未变时返回 304，不重复下载）。"""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/"):
        resp.headers.setdefault("Cache-Control", "no-cache")
    return resp


WEB = ROOT / "web"
WEB_V3 = ROOT / "web_v3"
ADMIN_WEB = ROOT / "admin_web"
app.mount("/fe-assets", StaticFiles(directory=WEB / "assets"), name="fe-assets")
app.mount("/static", StaticFiles(directory=WEB_V3), name="static")          # /legacy 页引用的旧路径
app.mount("/admin-static", StaticFiles(directory=ADMIN_WEB), name="admin-static")
app.mount("/v3", StaticFiles(directory=WEB_V3, html=True), name="v3")
app.mount("/bridge", StaticFiles(directory=ROOT / "web_bridge"), name="bridge")   # 我们自己的前端桥接脚本


@app.on_event("startup")
def _start_queue():
    if os.getenv("MIANJIN_NO_QUEUE") != "1":
        from api.deps import get_follow, get_queue
        get_queue().start()
        get_follow()                      # 挂上关注公司服务：每日补烤、进度判断


@app.get("/api/v2/content")
def content():
    """新前端 content-data 的同一份数据，便于联调时直接查看。"""
    return build_content(get_deps().store, follow=_follow_or_none())


def _follow_or_none():
    try:
        from api.deps import get_follow
        return get_follow()
    except Exception:  # noqa: BLE001
        return None


@app.get("/", response_class=HTMLResponse)
def index():
    """每次请求都读模板并注入最新数据：重新导入前端或新帖入库后，刷新即可看到。"""
    template = (WEB / "index.template.html").read_text(encoding="utf-8")
    content = build_content(get_deps().store, follow=_follow_or_none())
    return HTMLResponse(render_index(template, content, assets=load_assets(content)))


@app.get("/admin")
def admin():
    return FileResponse(ADMIN_WEB / "index.html")


@app.get("/admin/jam")
def admin_jam():
    return FileResponse(ADMIN_WEB / "jam.html")


@app.get("/legacy")
def legacy():
    return FileResponse(WEB_V3 / "legacy" / "index.html")
