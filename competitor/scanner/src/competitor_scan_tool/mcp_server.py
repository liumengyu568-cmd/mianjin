"""FastMCP surface used by Pi Agent."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP

from .scanner import PROJECT_ROOT, initialize_baseline, run_scan, workspace_dirs


mcp = FastMCP(
    "competitor-scan-tool",
    instructions=(
        "扫描37个竞对网站和20个X账号，并把本轮更新网址与抓取正文保存为JSON。"
        "工具返回JSON路径和摘要；需要正文时读取该文件。未能确认不等于没有更新。"
    ),
)


def _compact(document: dict[str, Any], *, output_path: str | None = None) -> dict[str, Any]:
    value = {
        "scan_id": document["scan_id"],
        "generated_at": document["generated_at"],
        "window_hours": document["window_hours"],
        "summary": document["summary"],
        "unconfirmed_sources": document.get("unconfirmed_sources", []),
    }
    if output_path is not None:
        value["output_path"] = output_path
    return value


def initialize_competitor_baseline(hours: int = 24) -> dict[str, Any]:
    """首次使用时初始化37个网站的变化基线；X账号不需要基线。"""

    return initialize_baseline(hours=hours)


def scan_competitor_updates(hours: int = 24, x_headless: bool = False) -> dict[str, Any]:
    """扫描最近1–168小时更新；常用值为24或72，并生成含网址和正文的JSON。"""

    artifact = run_scan(hours=hours, x_headless=x_headless)
    result = _compact(artifact.document, output_path=str(artifact.output_path.resolve()))
    result["elapsed_seconds"] = round(artifact.elapsed_seconds, 2)
    return result


def get_latest_scan() -> dict[str, Any]:
    """不联网，返回最近一次扫描JSON的位置和紧凑摘要。"""

    path = workspace_dirs(PROJECT_ROOT)[0] / "latest_scan.json"
    if not path.exists():
        return {
            "available": False,
            "message": "还没有扫描结果，请先调用 scan_competitor_updates。",
        }
    document = json.loads(path.read_text(encoding="utf-8"))
    return {
        "available": True,
        **_compact(document, output_path=str(path.resolve())),
    }


mcp.tool()(initialize_competitor_baseline)
mcp.tool()(scan_competitor_updates)
mcp.tool()(get_latest_scan)


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
