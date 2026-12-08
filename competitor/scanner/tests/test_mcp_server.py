from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from competitor_scan_tool import mcp_server
from competitor_scan_tool.scanner import ScanArtifact


class McpServerTests(unittest.TestCase):
    def test_scan_tool_returns_compact_payload_and_output_path(self):
        document = {
            "scan_id": "scan-1",
            "generated_at": "2026-11-04T10:00:00+08:00",
            "window_hours": 24,
            "summary": {"source_count": 57, "item_count": 2},
            "items": [{"page_content": "very long body"}],
            "unconfirmed_sources": [{"source_id": "x-demo", "error": "blocked"}],
        }
        artifact = ScanArtifact(Path("/tmp/scan-1.json"), document, 12.5)
        with patch.object(mcp_server, "run_scan", return_value=artifact) as run:
            result = mcp_server.scan_competitor_updates(hours=24, x_headless=False)

        run.assert_called_once_with(hours=24, x_headless=False)
        self.assertEqual(result["output_path"], str(Path("/tmp/scan-1.json").resolve()))
        self.assertEqual(result["scan_id"], "scan-1")
        self.assertEqual(result["summary"]["source_count"], 57)
        self.assertEqual(result["unconfirmed_sources"][0]["source_id"], "x-demo")
        self.assertNotIn("items", result)
        self.assertNotIn("page_content", json.dumps(result))

    def test_get_latest_scan_reports_missing_file(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(mcp_server, "PROJECT_ROOT", Path(directory)):
                result = mcp_server.get_latest_scan()

        self.assertFalse(result["available"])

    def test_get_latest_scan_is_compact(self):
        document = {
            "scan_id": "scan-2",
            "generated_at": "2026-11-04T10:00:00+08:00",
            "window_hours": 72,
            "summary": {"source_count": 57, "item_count": 1},
            "items": [{"page_content": "body"}],
            "unconfirmed_sources": [],
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "state").mkdir()
            (root / "state" / "latest_scan.json").write_text(
                json.dumps(document), encoding="utf-8"
            )
            with patch.object(mcp_server, "PROJECT_ROOT", root):
                result = mcp_server.get_latest_scan()

        self.assertTrue(result["available"])
        self.assertEqual(result["scan_id"], "scan-2")
        self.assertNotIn("items", result)


if __name__ == "__main__":
    unittest.main()
