from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from competitor_scan_tool.scanner import load_source_configs, run_scan


NOW = datetime(2026, 11, 4, 10, tzinfo=timezone.utc)


def web_result(status: str = "是") -> SimpleNamespace:
    updates = [
        SimpleNamespace(
            title="Website launch",
            url="https://example.test/update",
            published_at="2026-11-04T08:00:00+00:00",
            time_evidence="feed timestamp",
        )
    ] if status == "是" else []
    return SimpleNamespace(
        source_id="web",
        website_name="Website",
        source_url="https://example.test",
        status=status,
        updates=updates,
        error=None,
    )


def x_result(status: str = "是") -> SimpleNamespace:
    posts = [
        SimpleNamespace(
            text="X post body",
            url="https://x.com/demo/status/123",
            published_at=NOW,
        )
    ] if status == "是" else []
    return SimpleNamespace(
        company="Demo",
        handle="demo",
        status=status,
        posts=posts,
        error="" if status != "未能确认" else "browser blocked",
    )


class ScannerTests(unittest.TestCase):
    def test_project_config_contains_37_websites_and_20_x_accounts(self):
        websites, accounts = load_source_configs()

        self.assertEqual(len(websites), 37)
        self.assertEqual(len(accounts), 20)

    def test_invalid_hours_fail_before_any_scanner_runs(self):
        scan_websites = Mock()
        scan_x = Mock()
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "1到168"):
                run_scan(
                    hours=0,
                    project_root=Path(directory),
                    _websites=[{"id": "web", "name": "Website", "url": "https://example.test"}],
                    _x_accounts=[],
                    _scan_websites=scan_websites,
                    _scan_x=scan_x,
                    _now=lambda: NOW,
                )

        scan_websites.assert_not_called()
        scan_x.assert_not_called()

    def test_x_startup_failure_isolated_and_website_item_is_written(self):
        article = SimpleNamespace(
            original_text="Full website page",
            extraction_status="success",
            extraction_method="trafilatura",
            fetched_at=NOW.isoformat(),
            error=None,
        )
        accounts = [
            {"order": 1, "category": "AI", "company": "Demo", "handle": "demo", "importance": "P0"}
        ]
        with tempfile.TemporaryDirectory() as directory:
            artifact = run_scan(
                hours=24,
                project_root=Path(directory),
                _websites=[{"id": "web", "name": "Website", "url": "https://example.test"}],
                _x_accounts=accounts,
                _scan_websites=lambda *args, **kwargs: ([web_result()], {"version": 1, "sources": {}}),
                _scan_x=Mock(side_effect=RuntimeError("browser failed")),
                _fetch_article=lambda url: article,
                _now=lambda: NOW,
            )

        self.assertEqual(artifact.document["summary"]["source_count"], 2)
        self.assertEqual(artifact.document["summary"]["unconfirmed_source_count"], 1)
        self.assertEqual(artifact.document["items"][0]["page_content"], "Full website page")
        self.assertEqual(artifact.document["unconfirmed_sources"][0]["source_id"], "x-demo")

    def test_article_failure_preserves_item_and_x_post_is_direct_content(self):
        failed_article = SimpleNamespace(
            original_text="",
            extraction_status="failed",
            extraction_method="",
            fetched_at=NOW.isoformat(),
            error="blocked",
        )
        with tempfile.TemporaryDirectory() as directory:
            artifact = run_scan(
                hours=72,
                project_root=Path(directory),
                _websites=[{"id": "web", "name": "Website", "url": "https://example.test"}],
                _x_accounts=[{"order": 1, "category": "AI", "company": "Demo", "handle": "demo", "importance": "P0"}],
                _scan_websites=lambda *args, **kwargs: ([web_result()], {"version": 1, "sources": {}}),
                _scan_x=lambda *args, **kwargs: [x_result()],
                _fetch_article=lambda url: failed_article,
                _now=lambda: NOW,
            )

        by_url = {value["url"]: value for value in artifact.document["items"]}
        self.assertEqual(by_url["https://example.test/update"]["content_status"], "failed")
        self.assertEqual(by_url["https://example.test/update"]["error"], "blocked")
        self.assertEqual(by_url["https://x.com/demo/status/123"]["page_content"], "X post body")
        self.assertEqual(by_url["https://x.com/demo/status/123"]["extraction_method"], "x-post")

    def test_scan_writes_a_run_directory_and_keeps_state_out_of_the_scanner(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = run_scan(
                hours=24,
                project_root=root,
                _websites=[{"id": "web", "name": "Website", "url": "https://example.test"}],
                _x_accounts=[],
                _scan_websites=lambda *args, **kwargs: ([web_result()], {"version": 1, "sources": {"web": {}}}),
                _scan_x=lambda *args, **kwargs: [],
                _fetch_article=lambda url: SimpleNamespace(original_text="body", extraction_status="success"),
                _now=lambda: NOW,
            )

            scan_hash = artifact.document["scan_id"].rsplit("-", 1)[-1]
            self.assertEqual(artifact.output_path, root / "runs" / f"2026-11-04_{scan_hash}" / "scan.json")
            self.assertTrue(artifact.output_path.exists())
            self.assertTrue((root / "state" / "state.json").exists())
            self.assertTrue((root / "state" / "latest_scan.json").exists())
            self.assertFalse((root / "data").exists())
            self.assertFalse((root / "output").exists())

    def test_installed_scanner_uses_the_shared_agent_workspace(self):
        from competitor_brief.infrastructure.paths import WORKSPACE_ROOT
        from competitor_scan_tool.scanner import PROJECT_ROOT, workspace_dirs

        state_dir, runs_dir = workspace_dirs()
        self.assertEqual(WORKSPACE_ROOT, PROJECT_ROOT.parent.resolve())
        self.assertEqual(state_dir, WORKSPACE_ROOT / "state")
        self.assertEqual(runs_dir, WORKSPACE_ROOT / "runs")


if __name__ == "__main__":
    unittest.main()


class DateScanTests(unittest.TestCase):
    """``target_date`` scans one Beijing calendar day and leaves the shared baseline alone."""

    def _update(self, url: str, published_at: str) -> SimpleNamespace:
        return SimpleNamespace(title=url, url=url, published_at=published_at, time_evidence="feed")

    def test_keeps_only_items_from_the_target_day_and_skips_the_baseline(self):
        from datetime import date

        today = datetime(2026, 11, 25, 6, tzinfo=timezone.utc)  # 14:00 Beijing
        web = SimpleNamespace(
            source_id="web",
            website_name="Website",
            source_url="https://example.test",
            status="是",
            error=None,
            updates=[
                self._update("https://example.test/in", "2026-11-19T03:00:00+00:00"),        # 11:00 Beijing, 19th
                self._update("https://example.test/late", "2026-11-19T15:30:00+00:00"),      # 23:30 Beijing, 19th
                self._update("https://example.test/date-only", "2026-11-19T00:00:00+00:00"), # date-only 19th
                self._update("https://example.test/next", "2026-11-19T16:30:00+00:00"),      # 00:30 Beijing, 20th
                self._update("https://example.test/prev", "2026-11-18T00:00:00+00:00"),      # date-only 18th
            ],
        )
        x_posts = [
            SimpleNamespace(text="on the day", url="https://x.com/demo/status/1", published_at=datetime(2026, 11, 19, 10, tzinfo=timezone.utc)),
            SimpleNamespace(text="day after", url="https://x.com/demo/status/2", published_at=datetime(2026, 11, 20, 2, tzinfo=timezone.utc)),
        ]
        seen: dict = {}

        def scan_websites(sources, state, *, hours, baseline, now):
            seen.update(state=state, now=now, hours=hours)
            return [web], {"version": 1, "sources": {"web": {"known_links": {}}}}

        def scan_x(accounts, *, hours, headless, window_end=None):
            seen["x_window_end"] = window_end
            return [SimpleNamespace(company="Demo", handle="demo", status="是", posts=x_posts, error="")]

        article = SimpleNamespace(original_text="body", extraction_status="success", extraction_method="t", fetched_at="", error=None)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "state").mkdir()
            (root / "state" / "state.json").write_text('{"version": 1, "sources": {"web": {"last_checked_at": "x"}}}', encoding="utf-8")
            artifact = run_scan(
                hours=72,
                project_root=root,
                commit_state=False,
                target_date=date(2026, 11, 19),
                _websites=[{"id": "web", "name": "Website", "url": "https://example.test"}],
                _x_accounts=[{"order": 1, "category": "AI", "company": "Demo", "handle": "demo", "importance": "P0"}],
                _scan_websites=scan_websites,
                _scan_x=scan_x,
                _fetch_article=lambda url: article,
                _now=lambda: today,
            )
            run_dir = artifact.output_path.parent
            state_after = (root / "state" / "state.json").read_text(encoding="utf-8")
            pending_state = (run_dir / "state.next.json").exists()
            latest = (root / "state" / "latest_scan.json").exists()

        urls = sorted(item["url"] for item in artifact.document["items"])
        self.assertEqual(urls, [
            "https://example.test/date-only",
            "https://example.test/in",
            "https://example.test/late",
            "https://x.com/demo/status/1",
        ])
        # Window = 19th 00:00–24:00 Beijing; baseline not read, not written, not staged.
        self.assertEqual(seen["state"], {"version": 1, "sources": {}})
        self.assertEqual(seen["now"].isoformat(), "2026-11-20T00:00:00+08:00")
        self.assertEqual(seen["hours"], 24)
        self.assertEqual(seen["x_window_end"].isoformat(), "2026-11-20T00:00:00+08:00")
        self.assertIn("last_checked_at", state_after)
        self.assertFalse(pending_state)
        self.assertFalse(latest)
        self.assertEqual(artifact.document["target_date"], "2026-11-19")
        self.assertEqual(artifact.document["window_start"], "2026-11-19T00:00:00+08:00")
        self.assertTrue(run_dir.name.startswith("2026-11-19_"))

    def test_today_ends_now_and_future_days_are_refused(self):
        from datetime import date

        from competitor_scan_tool.scanner import day_window

        now = datetime(2026, 11, 25, 6, tzinfo=timezone.utc)
        start, end = day_window(date(2026, 11, 25), now)
        self.assertEqual(start.isoformat(), "2026-11-25T00:00:00+08:00")
        self.assertEqual(end, now)
        with self.assertRaisesRegex(ValueError, "未来"):
            day_window(date(2026, 11, 26), now)
