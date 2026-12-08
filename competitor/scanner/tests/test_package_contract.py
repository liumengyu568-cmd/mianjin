from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class PackageContractTests(unittest.TestCase):
    def test_lightweight_copy_excludes_ui_translation_and_wechat(self):
        forbidden = [
            ROOT / "src" / "competitor_brief" / "ui",
            ROOT / "src" / "competitor_brief" / "infrastructure" / "translation",
            ROOT / "src" / "competitor_brief" / "collectors" / "social" / "wechat.py",
        ]

        self.assertEqual([str(path.relative_to(ROOT)) for path in forbidden if path.exists()], [])

    def test_pi_mcp_example_points_to_standalone_copy(self):
        value = json.loads((ROOT / ".pi" / "mcp.json.example").read_text(encoding="utf-8"))
        server = value["mcpServers"]["competitor_tracker"]

        self.assertIn("/scanner/.venv/bin/", server["command"])
        self.assertTrue(server["command"].endswith("/.venv/bin/competitor-scan-mcp"))
        self.assertEqual(server["args"], [])
        self.assertNotIn("competitor-brief-mvp", json.dumps(server))
        self.assertGreaterEqual(server["timeout"], 900)
        self.assertEqual(server["exposure"], "direct")

    def test_readme_documents_required_pi_workflow(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")

        for expected in (
            "initialize_competitor_baseline",
            "scan_competitor_updates",
            "get_latest_scan",
            "24",
            "72",
            "X",
        ):
            self.assertIn(expected, readme)

    def test_root_mcp_entry_can_find_src_without_editable_path(self):
        code = (
            "import sys; "
            f"sys.path=[{str(ROOT)!r}] + [p for p in sys.path if p != {str(ROOT / 'src')!r}]; "
            "import mcp_server; print('entry-import-ok')"
        )

        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("entry-import-ok", completed.stdout)


if __name__ == "__main__":
    unittest.main()
