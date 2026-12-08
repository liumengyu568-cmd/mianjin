"""Canonical project paths with compatibility helpers for legacy locations."""

from __future__ import annotations

import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[3]

# The agent workspace that holds runtime data, one level above the scanner package.
# runs/  : one directory per scan run (scan.json, candidates.json, decisions.json, draft.md ...)
# state/ : scan baseline, latest scan pointer and the X browser profile
# Override with COMPETITOR_WORKSPACE when the scanner is installed elsewhere.
WORKSPACE_ROOT = Path(os.environ.get("COMPETITOR_WORKSPACE") or PROJECT_ROOT.parent).expanduser()
if not WORKSPACE_ROOT.is_absolute():
    WORKSPACE_ROOT = PROJECT_ROOT.parent / WORKSPACE_ROOT
WORKSPACE_ROOT = WORKSPACE_ROOT.resolve()
STATE_DIR = WORKSPACE_ROOT / "state"
RUNS_DIR = WORKSPACE_ROOT / "runs"
CONFIG_DIR = PROJECT_ROOT / "config"
DATA_DIR = PROJECT_ROOT / "data"
CONTENT_DIR = DATA_DIR / "content"
CONTENT_ARTICLES_DIR = CONTENT_DIR / "articles"
REPORTS_DIR = PROJECT_ROOT / "reports"


def preferred_path(canonical: Path, legacy: Path) -> Path:
    """Use a canonical file when present, otherwise retain the legacy path."""

    return canonical if canonical.exists() else legacy
