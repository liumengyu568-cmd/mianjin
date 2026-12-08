"""新前端数据：库里面经 → content-data 格式；页面注入；前端导入脚本。"""
import json

from api.content import build_content, render_index, strip_no

CATALOG = [{"id": "kimi", "name": "KIMI", "aliases": ["月之暗面"], "artCrops": [[0, 0, 1, 1], [0, 0, 1, 1]], "artSize": [2, 2]},
           {"id": "baidu", "name": "百度", "aliases": []}]


def test_build_content_verbatim(indexed):
    store, _ = indexed
    c = build_content(store, CATALOG)
    assert [x["id"] for x in c["companies"]] == ["kimi", "baidu"]          # 没有「其他」帖子就不出现
    assert c["posts"]["baidu"] == [] and len(c["posts"]["kimi"]) == 2
    all_q = {q.qid: q.text for q in store.get_questions()}
    for p in c["posts"]["kimi"]:
        doc = store.get_canonical(p["id"])
        for t in p["questions"] + p["followups"] + p["reflection"]:
            assert t in doc.text                                            # 逐字来自规范原文
        assert p["imageCount"] == len(p["images"])
    a = next(p for p in c["posts"]["kimi"] if p["title"].startswith("文转码"))
    assert a["questions"][0] == "自我介绍" and "反问：团队现在主要在做什么" in a["followups"]
    assert not any(t.endswith("反问") for t in a["followups"])
    assert a["date"] == "2025-10-18" and a["tags"].startswith("#")
    assert "一周后oc，整体面试体验很好，面试官人很nice" in a["reflection"]


def test_strip_no():
    assert strip_no("3、对prompt的输出") == ("对prompt的输出", "3")
    assert strip_no("Q2 长上下文") == ("长上下文", "2")
    assert strip_no("7、") == ("7、", "7")
    assert strip_no("没有题号") == ("没有题号", None)


def test_canonical_event_shows_under_followed_company_id(indexed):
    store, _ = indexed
    catalog = [{'id': 'u-old-kimi', 'name': 'Kimi', 'aliases': ['月之暗面']}]
    content = build_content(store, catalog)
    assert len(content['posts']['u-old-kimi']) == 2
    assert 'other' not in content['posts']
    pid = content['posts']['u-old-kimi'][0]['id']
    store.hide_post(pid)
    assert len(build_content(store, catalog)['posts']['u-old-kimi']) == 1


def test_render_index_escapes_script():
    html = render_index('<script id="content-data">__MIANJIN_CONTENT_JSON__</script>',
                        {"posts": {"x": [{"title": "</script><b>"}]}})
    assert "</script><b>" not in html and json.loads(html.split(">", 1)[1].rsplit("<", 1)[0])


def test_import_frontend(tmp_path, monkeypatch):
    import base64
    import scripts.import_frontend as imp
    png = base64.b64encode(b"\x89PNG" + b"0" * 400).decode()
    src = tmp_path / "fe.html"
    src.write_text(
        "<html><head><style>@font-face{src:url(data:font/ttf;base64," + png + ")}</style></head><body>"
        '<script id="content-data" type="application/json">{"companies":[{"id":"kimi"}],"posts":{}}</script>'
        '<script id="asset-data" type="application/json">{"toaster":"data:image/png;base64,' + png + '"}</script>'
        "<script>for(const [key,uri] of Object.entries(assets)){const [head,encoded]=uri.split(',');}"
        "const keyFor=(c,p)=>c.id+'/'+p.id;function a(){const files=galleryFiles.get(key)||[];}"
        "function b(){const files=galleryFiles.get(lightKey)||[];}</script></body></html>", encoding="utf-8")
    monkeypatch.setattr(imp, "WEB", tmp_path / "web")
    monkeypatch.setattr(imp, "ASSETS", tmp_path / "web" / "assets")
    imp.main(str(src))
    out = (tmp_path / "web" / "index.template.html").read_text(encoding="utf-8")
    assert "__MIANJIN_CONTENT_JSON__" in out and "base64" not in out
    assert "__MIANJIN_ASSETS_JSON__" in out and "serverImages(lightKey)" in out and "/bridge/follow.js" in out
    assert json.loads((tmp_path / "web" / "frontend-assets.json").read_text())["toaster"] == "/fe-assets/toaster.png"
    assert (tmp_path / "web" / "assets" / "toaster.png").exists()
    assert json.loads((tmp_path / "web" / "frontend-demo-content.json").read_text())["companies"][0]["id"] == "kimi"
