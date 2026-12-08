"""Regression: X scanning failed under MCP with
"It looks like you are using Playwright Sync API inside the asyncio loop."

FastMCP runs tool functions on its asyncio event-loop thread. Playwright's sync API refuses
to start on a thread with a running loop, so every X account came back as 未能确认 while
CLI runs and the other unit tests (no event loop) passed.
"""

from __future__ import annotations

import asyncio
import functools
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from competitor_scan_tool import mcp_server
from competitor_scan_tool.scanner import run_scan

NOW = datetime(2026, 11, 6, 8, tzinfo=timezone.utc)
ACCOUNT = {"company": "Demo", "handle": "demo"}


def _x_result_after(check) -> list[SimpleNamespace]:
    check()
    return [
        SimpleNamespace(
            company="Demo",
            handle="demo",
            status="是",
            posts=[SimpleNamespace(text="post", url="https://x.com/demo/status/1", published_at=NOW)],
            error="",
        )
    ]


def _start_real_sync_playwright() -> None:
    # Starts only the Playwright driver (no browser), which is where the loop check happens.
    with sync_playwright():
        pass


def _scan(project_root: Path, check, **kwargs):
    return run_scan(
        hours=24,
        project_root=project_root,
        _websites=[],
        _x_accounts=[ACCOUNT],
        _scan_websites=lambda *args, **kw: ([], {"sources": {}}),
        _scan_x=lambda accounts, hours, headless: _x_result_after(check),
        _fetch_article=lambda url: None,
        _now=lambda: NOW,
        **kwargs,
    )


def _x_sources(document: dict) -> list[dict]:
    return [source for source in document.get("unconfirmed_sources", []) if source.get("source_id", "").startswith("x-")]


class EventLoopSafetyTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def test_x_scanner_never_runs_on_a_thread_with_a_running_event_loop(self):
        def assert_no_running_loop():
            with self.assertRaises(RuntimeError):
                asyncio.get_running_loop()

        async def inside_loop():
            return _scan(self.root, assert_no_running_loop)

        artifact = asyncio.run(inside_loop())
        self.assertEqual(_x_sources(artifact.document), [])
        self.assertEqual(artifact.document["summary"]["unconfirmed_source_count"], 0)

    def test_real_sync_playwright_starts_when_scan_is_called_inside_an_event_loop(self):
        async def inside_loop():
            return _scan(self.root, _start_real_sync_playwright)

        artifact = asyncio.run(inside_loop())
        errors = [source["error"] for source in _x_sources(artifact.document)]
        self.assertEqual(errors, [], f"X scan failed inside event loop: {errors}")

    def test_scan_tool_called_through_fastmcp_dispatch_scans_x(self):
        real_scan = functools.partial(_scan, self.root, _start_real_sync_playwright)

        def fake_run_scan(hours, x_headless):
            return real_scan()

        async def call_tool():
            with patch.object(mcp_server, "run_scan", side_effect=fake_run_scan):
                return await mcp_server.mcp.call_tool("scan_competitor_updates", {"hours": 24, "x_headless": True})

        result = asyncio.run(call_tool())
        text = str(result)
        self.assertNotIn("Playwright Sync API inside the asyncio loop", text)
        self.assertIn('"unconfirmed_source_count": 0', text.replace("\\n", "\n").replace('\\"', '"'))

    def test_x_scanner_exceptions_still_become_unconfirmed_sources(self):
        def boom():
            raise RuntimeError("browser blocked")

        artifact = _scan(self.root, boom)
        self.assertEqual([source["error"] for source in _x_sources(artifact.document)], ["browser blocked"])


if __name__ == "__main__":
    unittest.main()
