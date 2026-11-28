"""新前端接口的格式转换：结构符合前端约定、原文逐字不变、出处可解析。"""
from api.routes_v2 import build_result, post_to_front
from domain.schemas import Answer, AnswerBlock, Citation
from skills.rag_backtrack import build_post_view


def _posts(store):
    out = []
    for p in store.posts_in_status("indexed"):
        pv = build_post_view(p.post_id, store, {q.qid for q in store.get_questions(post_id=p.post_id)[:2]})
        out.append(post_to_front(pv, (p.title, ["Kimi", "实习"]), "http://127.0.0.1:8000"))
    return out


def test_post_shape_and_verbatim(indexed):
    store, _ = indexed
    posts = _posts(store)
    assert len(posts) == 2
    for p in posts:
        assert set(p["metadata"]) == {"company", "role", "round", "duration", "outcome", "background"}
        doc = store.get_canonical(p["id"])
        for e in p["events"]:
            for q in e["questions"]:
                assert q["text"] in doc.text                     # 原文逐字
                if "ocr" in q:
                    assert q["ocr"]["imageUrl"].startswith("http://")
    a = next(p for p in posts if p["title"].startswith("文转码"))
    assert a["metadata"]["outcome"] == {"text": "已offer", "from": "标题"}
    assert a["metadata"]["round"]["text"] == "一面 / 二面"
    fu = [q["followUp"] for e in a["events"] for q in e["questions"] if "followUp" in q]
    assert {"target": "简历项目", "targetQid": None, "relation": "原文明确"} in fu
    assert any(f["target"] == "第 2 题" for f in fu)
    ocr_post = next(p for p in posts if p is not a)
    assert any("ocr" in q for e in ocr_post["events"] for q in e["questions"])


def test_build_result_claims_and_analysis(indexed):
    store, _ = indexed
    posts = _posts(store)
    qid = posts[0]["events"][0]["questions"][1]["qid"]
    ans = Answer(sample_note="x", blocks=[
        AnswerBlock(kind="高频考点", text="常问「评测」", citations=[Citation(qid=qid)]),
        AnswerBlock(kind="AI分析", text="建议先区分质量与效果", citations=[Citation(qid=qid)]),
        AnswerBlock(kind="流程", text="无效出处", citations=[Citation(qid="nope")])])
    r = build_result("AI 产品 评测", posts, ans, ["近 3 个月只找到 1 篇，已扩大到近半年"],
                     [{"label": "只看 Kimi", "filters": {"company_ids": ["kimi"]}}], 3, lambda c: "Kimi")
    assert r["sampleCount"] == 2 and r["limitedEvidence"] is True
    assert [c["kind"] for c in r["claims"]] == ["高频考点"]
    assert r["claims"][0]["citations"][0]["postId"] == posts[0]["id"]
    assert r["analysis"] == "建议先区分质量与效果"
    assert r["refinements"] == [{"label": "只看 Kimi", "query": "Kimi AI 产品 评测"}]
    assert r["dateRange"]["start"] <= r["dateRange"]["end"]


def test_empty_and_notice():
    r = build_result("x", [], None, ["已放宽"], [], 3, notice="总结暂时没有生成成功")
    assert r["posts"] == [] and r["claims"] == [] and r["relaxations"] == ["已放宽", "总结暂时没有生成成功"]
