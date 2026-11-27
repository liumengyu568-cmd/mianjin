"""FastAPI 入口：python scripts/run_server.py → http://localhost:8000"""
from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from api import routes_admin, routes_post, routes_search
from infra.settings import ROOT

app = FastAPI(title="面筋")
app.include_router(routes_search.router, prefix="/api")
app.include_router(routes_post.router, prefix="/api")
app.include_router(routes_admin.router, prefix="/api")
WEB = ROOT / "web"
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


@app.get("/admin")
def admin():
    return FileResponse(WEB / "admin.html")
