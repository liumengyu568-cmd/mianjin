import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("USE_LOCAL_MODELS", "0")

import pytest


@pytest.fixture
def store(tmp_path):
    from infra.db import Store
    return Store(tmp_path / "t.db")


@pytest.fixture
def kimi_docs():
    from skills.memory_canonical import build_canonical
    from tests.fixture_util import load_fixture
    out = {}
    for name in ("kimi_a", "kimi_b"):
        raw, ocr = load_fixture(name)
        out[name] = (raw, ocr, build_canonical(raw.post_id, raw.title, raw.body, ocr, raw.tags))
    return out
