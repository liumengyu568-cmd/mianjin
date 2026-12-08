"""Command-line entry used by the orchestrator (no MCP, no asyncio loop).

    python -m competitor_scan_tool.cli scan --hours 24 [--headless] [--defer-state]
    python -m competitor_scan_tool.cli scan --date 2026-11-19 [--headless]
    python -m competitor_scan_tool.cli baseline --hours 24
    python -m competitor_scan_tool.cli commit-state <run dir>

Each command prints exactly one JSON object on stdout; progress and library output go to
stderr so the caller can parse stdout safely.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any, Callable

from .scanner import PENDING_STATE_NAME, commit_run_state, initialize_baseline, run_scan


def _scan(args: argparse.Namespace) -> dict[str, Any]:
    artifact = run_scan(
        hours=args.hours,
        x_headless=args.headless,
        commit_state=not args.defer_state,
        target_date=args.date,
    )
    document = artifact.document
    run_dir = artifact.output_path.parent
    result: dict[str, Any] = {
        "scan_id": document["scan_id"],
        "generated_at": document["generated_at"],
        "window_hours": document["window_hours"],
        "summary": document["summary"],
        "unconfirmed_sources": document.get("unconfirmed_sources", []),
        "output_path": str(artifact.output_path.resolve()),
        "run_dir": str(run_dir.resolve()),
        "elapsed_seconds": round(artifact.elapsed_seconds, 2),
    }
    for key in ("target_date", "window_start", "window_end"):
        if key in document:
            result[key] = document[key]
    if args.defer_state and (run_dir / PENDING_STATE_NAME).exists():
        result["state_next_path"] = str((run_dir / PENDING_STATE_NAME).resolve())
    return result


def _baseline(args: argparse.Namespace) -> dict[str, Any]:
    return initialize_baseline(hours=args.hours)


def _commit_state(args: argparse.Namespace) -> dict[str, Any]:
    return {"committed": True, "state_path": str(commit_run_state(Path(args.run_dir)).resolve())}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="competitor-scan", description="竞对扫描器命令行入口")
    commands = parser.add_subparsers(dest="command", required=True)

    scan = commands.add_parser("scan", help="扫描全部来源，写入 runs/<日期>_<id>/scan.json")
    scan.add_argument("--hours", type=int, default=24)
    scan.add_argument("--headless", action="store_true", help="X 使用无头浏览器")
    scan.add_argument(
        "--date",
        type=date.fromisoformat,
        help="扫描指定日期（北京时间 00:00–24:00，YYYY-MM-DD）；不读取也不更新扫描基线",
    )
    scan.add_argument("--defer-state", action="store_true", help="新基线写入运行目录，等定稿后再提交")
    scan.set_defaults(handler=_scan)

    baseline = commands.add_parser("baseline", help="初始化网站扫描基线")
    baseline.add_argument("--hours", type=int, default=24)
    baseline.set_defaults(handler=_baseline)

    commit = commands.add_parser("commit-state", help="把运行目录里的 state.next.json 提交为扫描基线")
    commit.add_argument("run_dir")
    commit.set_defaults(handler=_commit_state)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler: Callable[[argparse.Namespace], dict[str, Any]] = args.handler
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = handler(args)
    except Exception as error:  # noqa: BLE001 - reported to the caller as JSON
        print(json.dumps({"error": type(error).__name__, "message": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
