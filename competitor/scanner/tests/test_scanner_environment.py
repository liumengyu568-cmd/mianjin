from __future__ import annotations

import subprocess
import unittest
from pathlib import Path


SCANNER = Path(__file__).resolve().parents[1]
PYTHON = SCANNER / ".venv" / "bin" / "python"
ENTRYPOINT = SCANNER / ".venv" / "bin" / "competitor-scan-mcp"


class ScannerEnvironmentTests(unittest.TestCase):
    def test_editable_install_and_entrypoint_resolve_to_local_scanner(self):
        completed = subprocess.run(
            [
                str(PYTHON),
                "-c",
                (
                    "import competitor_scan_tool, competitor_scan_tool.scanner as scanner; "
                    "print(competitor_scan_tool.__file__); print(scanner.PROJECT_ROOT)"
                ),
            ],
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = completed.stdout.strip().splitlines()
        self.assertEqual(Path(lines[0]).resolve().parent, (SCANNER / "src" / "competitor_scan_tool").resolve())
        self.assertEqual(Path(lines[1]).resolve(), SCANNER.resolve())

        shebang = ENTRYPOINT.read_text(encoding="utf-8").splitlines()[0]
        self.assertEqual(shebang, f"#!{PYTHON}")


if __name__ == "__main__":
    unittest.main()
