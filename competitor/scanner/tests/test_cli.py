from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from competitor_scan_tool import cli
from competitor_scan_tool.scanner import commit_run_state, run_scan

NOW = datetime(2026, 11, 13, 9, tzinfo=timezone.utc)


def _scan(root: Path, *, commit_state: bool, state: dict):
    return run_scan(
        hours=24,
        project_root=root,
        commit_state=commit_state,
        _websites=[],
        _x_accounts=[],
        _scan_websites=lambda *args, **kwargs: ([], state),
        _scan_x=lambda *args, **kwargs: [],
        _fetch_article=lambda url: SimpleNamespace(),
        _now=lambda: NOW,
    )


class DeferredStateTests(unittest.TestCase):
    def test_deferred_scan_leaves_baseline_untouched_until_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "state").mkdir()
            baseline = root / "state" / "state.json"
            baseline.write_text(json.dumps({"version": 1, "sources": {"old": {}}}), encoding="utf-8")

            artifact = _scan(root, commit_state=False, state={"version": 1, "sources": {"new": {}}})
            run_dir = artifact.output_path.parent
            pending = run_dir / "state.next.json"

            self.assertEqual(json.loads(baseline.read_text(encoding="utf-8"))["sources"], {"old": {}})
            self.assertEqual(json.loads(pending.read_text(encoding="utf-8"))["sources"], {"new": {}})

            committed = commit_run_state(run_dir, project_root=root)
            self.assertEqual(committed, baseline)
            self.assertEqual(json.loads(baseline.read_text(encoding="utf-8"))["sources"], {"new": {}})
            self.assertFalse(pending.exists())
            with self.assertRaises(FileNotFoundError):
                commit_run_state(run_dir, project_root=root)

    def test_default_scan_still_commits_immediately_for_the_mcp_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            artifact = _scan(root, commit_state=True, state={"version": 1, "sources": {"new": {}}})
            self.assertTrue((root / "state" / "state.json").exists())
            self.assertFalse((artifact.output_path.parent / "state.next.json").exists())


class CliTests(unittest.TestCase):
    def _run(self, argv: list[str]) -> tuple[int, dict]:
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            code = cli.main(argv)
        lines = [line for line in buffer.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, "stdout must carry exactly one JSON line")
        return code, json.loads(lines[0])

    def test_scan_prints_one_json_object_with_run_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)

            def fake_run_scan(**kwargs):
                print("progress noise that must not reach stdout")
                return _scan(root, commit_state=kwargs["commit_state"], state={"version": 1, "sources": {}})

            with patch.object(cli, "run_scan", side_effect=fake_run_scan):
                code, result = self._run(["scan", "--hours", "24", "--defer-state"])

            self.assertEqual(code, 0)
            self.assertTrue(result["run_dir"].endswith("2026-11-13_" + result["scan_id"].rsplit("-", 1)[-1]))
            self.assertTrue(result["output_path"].endswith("/scan.json"))
            self.assertTrue(result["state_next_path"].endswith("/state.next.json"))
            self.assertIn("summary", result)

    def test_scan_with_date_passes_it_through_and_reports_the_day(self):
        from datetime import date

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            received = {}

            def fake_run_scan(**kwargs):
                received.update(kwargs)
                return run_scan(
                    hours=24,
                    project_root=root,
                    commit_state=kwargs["commit_state"],
                    target_date=kwargs["target_date"],
                    _websites=[],
                    _x_accounts=[],
                    _scan_websites=lambda *args, **kw: ([], {"version": 1, "sources": {}}),
                    _scan_x=lambda *args, **kw: [],
                    _fetch_article=lambda url: SimpleNamespace(),
                    _now=lambda: NOW,
                )

            with patch.object(cli, "run_scan", side_effect=fake_run_scan):
                code, result = self._run(["scan", "--date", "2026-11-10", "--defer-state"])

            self.assertEqual(code, 0)
            self.assertEqual(received["target_date"], date(2026, 11, 10))
            self.assertEqual(result["target_date"], "2026-11-10")
            self.assertIn("/2026-11-10_", result["run_dir"])
            self.assertNotIn("state_next_path", result)

    def test_errors_are_reported_as_json_with_exit_code_1(self):
        with patch.object(cli, "commit_run_state", side_effect=FileNotFoundError("missing")):
            code, result = self._run(["commit-state", "/nowhere"])
        self.assertEqual(code, 1)
        self.assertEqual(result, {"error": "FileNotFoundError", "message": "missing"})


if __name__ == "__main__":
    unittest.main()
