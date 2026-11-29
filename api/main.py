"""用户端服务：python scripts/run_server.py → http://127.0.0.1:8000

  /          面筋主页（水彩手写版前端，web/）
  /legacy    旧版搜索页（对照用）
测试控制台是独立服务（api/admin_main.py，默认 8001 端口），不在这里暴露。
"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api import routes_post, routes_search, routes_v2
from infra.settings import ROOT

app = FastAPI(title="面筋")
app.include_router(routes_search.router, prefix="/api")
app.include_router(routes_post.router, prefix="/api")
app.include_router(routes_v2.router, prefix="/api")
WEB = ROOT / "web"
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/legacy")
def legacy():
    return FileResponse(WEB / "legacy" / "index.html")


# 新前端用相对路径引用 styles.css / js/ / assets/ / fonts/，所以整个 web/ 挂在根路径；
# 放在最后注册，/api 等路由优先匹配。
app.mount("/", StaticFiles(directory=WEB, html=True), name="web")
