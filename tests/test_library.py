"""读者删除帖子：不再出现在面经库，可恢复，帖子本身仍在库里。"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import routes_library as rl
from api.content import build_content

CATALOG = [{"id": "kimi", "name": "KIMI", "aliases": ["kimi"]}]


def _ids(content):
    return {p["id"] for ps in content["posts"].values() for p in ps}


def test_hide_and_restore(indexed, monkeypatch):
    store, _ = indexed
    monkeypatch.setattr(rl, "get_deps", lambda: SimpleNamespace(store=store))
    before = _ids(build_content(store, catalog=CATALOG))
    pid = sorted(before)[0]
    assert rl.hide(pid)["ok"]
    after = _ids(build_content(store, catalog=CATALOG))
    assert pid not in after and after == before - {pid}
    assert store.get_post(pid) is not None                       # 只是不展示
    assert [h["id"] for h in rl.hidden()] == [pid]
    rl.hide(pid)                                                  # 重复删除不出错
    assert rl.restore(pid)["ok"]
    assert _ids(build_content(store, catalog=CATALOG)) == before
    with pytest.raises(HTTPException):
        rl.restore(pid)
    with pytest.raises(HTTPException):
        rl.hide("nope")
