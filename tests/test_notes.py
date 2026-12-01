"""烘焙笔记本：只能划原文、逐字核对、位置纠正、找回、导出。"""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import routes_notes as rn
from api.content import post_payload


@pytest.fixture
def env(indexed, monkeypatch):
    store, _ = indexed
    monkeypatch.setattr(rn, "get_deps", lambda: SimpleNamespace(store=store))
    post = store.posts_in_status("indexed")[0]
    return store, post, post_payload(store, post)


def _req(post, block, text, quote, note=""):
    s = text.index(quote)
    return rn.NoteIn(postId=post.post_id, companyId="kimi", block=block, start=s, end=s + len(quote),
                     quote=quote, note=note)


def test_create_list_patch_delete(env):
    store, post, pl = env
    q = pl["questions"][0]
    quote = q[: max(2, len(q) // 2)]
    v = rn.create_note(_req(post, "questions:0", q, quote))
    assert v["quote"] == quote and v["note"] == "" and v["label"] == "面试问题第 1 题"   # 允许只划线
    assert v["qid"] == pl["questionQids"][0] and v["stale"] is False
    assert v["companyName"]
    rn.patch_note(v["id"], rn.NotePatch(note="  先讲指标再讲方法  "))
    got = rn.get_notes(post.post_id)
    assert len(got) == 1 and got[0]["note"] == "先讲指标再讲方法"
    assert rn.delete_note(v["id"]) == {"ok": True}
    assert rn.get_notes() == []
    with pytest.raises(HTTPException):
        rn.delete_note(v["id"])


def test_reject_non_verbatim_and_bad_block(env):
    _, post, pl = env
    q = pl["questions"][0]
    with pytest.raises(HTTPException) as e:
        rn.create_note(rn.NoteIn(postId=post.post_id, block="questions:0", start=0, end=3, quote="不是原文xyz"))
    assert e.value.status_code == 400
    for bad in ("title:0", "questions", "questions:999"):
        with pytest.raises(HTTPException):
            rn.create_note(rn.NoteIn(postId=post.post_id, block=bad, start=0, end=2, quote=q[:2]))
    with pytest.raises(HTTPException) as e:
        rn.create_note(rn.NoteIn(postId="nope", block="questions:0", start=0, end=2, quote="ab"))
    assert e.value.status_code == 404


def test_offset_corrected_and_relocated(env):
    store, post, pl = env
    q = pl["questions"][1]
    quote = q[1:4]
    v = rn.create_note(rn.NoteIn(postId=post.post_id, block="questions:1", start=0, end=3, quote=quote))
    assert q[v["start"]:v["end"]] == quote                          # 位置偏了，按原文纠正
    # 段落序号变了（例如前端改版），按原文和前后文找回
    store.update_note(v["id"], block="questions:0", start=0, end=3)
    got = rn.get_notes()[0]
    assert got["block"] == "questions:1" and not got["stale"]
    store.update_note(v["id"], quote="根本不存在的一句话")
    assert rn.get_notes()[0]["stale"] is True


def test_markdown_export(env):
    _, post, pl = env
    q = pl["questions"][0]
    rn.create_note(_req(post, "questions:0", q, q[:3], note="想法一"))
    rn.create_note(_req(post, "questions:0", q, q[:2]))
    md = rn.to_markdown(rn.list_notes())
    assert md.startswith("# 烘焙笔记本") and "共 2 条" in md
    assert f"### {post.title}" in md and f"> {q[:3]}" in md and "想法一" in md
    assert "面试问题第 1 题" in md
