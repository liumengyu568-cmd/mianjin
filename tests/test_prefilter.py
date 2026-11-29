"""点开前预筛：规则粗筛、LLM 判型（含失败回退）、点击排序、提前换词、抽查。"""
import json
import random

from domain.schemas import SearchHit
from infra.llm import FakeLLM
from skills.scrape_prefilter import (CardJudgement, cutoff_rank, llm_classify, pick_audit, plan_clicks,
                                     rule_filter, similar_title)


def H(i, title, likes=0, typ="normal"):
    return SearchHit(post_id=f"p{i}", url="", title=title, rank=i, likes=likes, note_type=typ, keyword="Kimi AI产品 面经")


HITS = [H(0, "Kimi AI产品一面面经｜已oc", 50), H(1, "【急招】Kimi 产品实习内推"), H(2, "Kimi面试真题 1.0 附答案"),
        H(3, "分享一下", 3), H(4, "视频：我的面试", typ="video"), H(5, "字节 AI产品 二面凉经", 900),
        H(6, "Kimi AI产品经理面经（已复盘）")]


def test_rule_filter():
    keep, out = rule_filter(HITS, {"p6"}, ["Kimi AI产品经理面经(已复盘)"], ["急招", "内推"])
    reasons = {j.post_id: j.reason for j in out}
    assert reasons["p1"].startswith("命中排除词") and reasons["p4"] == "视频笔记" and reasons["p6"] == "已在库中"
    assert {h.post_id for h in keep} == {"p0", "p2", "p3", "p5"}
    assert similar_title("Kimi AI产品经理面经（已复盘）", "Kimi AI产品经理面经(已复盘)")


def _fake(system, user):
    labels = {"Kimi AI产品一面面经": ("面经", .95, "Kimi", "一面"), "Kimi面试真题": ("非面经", .9, "Kimi", None),
              "分享一下": ("疑似", .4, None, None), "字节 AI产品 二面凉经": ("面经", .9, "OpenAI", "二面")}
    items = []
    for line in user.split("\n"):
        if line.startswith("c"):
            cid, title = line.split("｜")[:2]
            lab = next((v for k, v in labels.items() if k in title), ("疑似", .5, None, None))
            items.append({"id": cid, "label": lab[0], "confidence": lab[1], "company": lab[2], "round": lab[3], "reason": "x"})
    return json.dumps({"items": items}, ensure_ascii=False)


def test_llm_classify_and_plan():
    keep = [HITS[0], HITS[2], HITS[3], HITS[5]]
    js = llm_classify(keep, "Kimi AI产品 面经", FakeLLM(_fake), "sys")
    j = {x.post_id: x for x in js}
    assert j["p0"].label == "面经" and j["p2"].label == "非面经"
    assert j["p5"].company is None            # 「OpenAI」不在标题里 → 不采信
    plan = plan_clicks(keep, j, budget=2, keyword="Kimi AI产品 面经")
    assert [h.post_id for h, _ in plan] == ["p0", "p5"]   # 疑似只在有剩余预算时点
    plan3 = plan_clicks(keep, j, budget=5, keyword="Kimi AI产品 面经")
    assert [h.post_id for h, _ in plan3] == ["p0", "p5", "p3"]
    assert plan_clicks(keep, j, budget=5, keyword="x", include_suspect=False)[-1][0].post_id == "p5"


def test_llm_failure_falls_back_and_caps():
    def boom(s, u):
        raise RuntimeError("down")
    js = {x.post_id: x for x in llm_classify(HITS[:4], "k", FakeLLM(boom), "sys")}
    assert all(x.source == "fallback" and x.label == "疑似" for x in js.values())
    assert len(plan_clicks(HITS[:4], js, budget=10, keyword="k", fallback_budget=3)) == 3
    js2 = {x.post_id: x for x in llm_classify(HITS[:2], "k", None, "sys")}
    assert all(x.source == "fallback" for x in js2.values())


def test_saturation_cutoff():
    hits = [H(i, f"t{i}") for i in range(12)]
    judged = {h.post_id: CardJudgement(post_id=h.post_id, label="非面经" if 2 <= h.rank <= 9 else "面经") for h in hits}
    assert cutoff_rank(hits, judged, 8) == 2
    assert [h.post_id for h, _ in plan_clicks(hits, judged, 10, "k", saturation_run=8)] == ["p0", "p1"]


def test_pick_audit_only_llm_skips():
    judged = {"p1": CardJudgement(post_id="p1", label="非面经", source="rule"),
              "p2": CardJudgement(post_id="p2", label="非面经", source="llm"),
              "p0": CardJudgement(post_id="p0", label="面经", source="llm")}
    assert [h.post_id for h in pick_audit(HITS[:3], judged, 3, random.Random(0))] == ["p2"]


def test_scrape_keyword_flow(store, monkeypatch):
    """搜索 → 预筛 → 只点开清单里的卡片；决策与点开情况落表。"""
    from agents import ingest_pipeline
    from domain.schemas import RawPost
    from infra.settings import policies
    import skills.scrape_fetch as sf
    import skills.scrape_search as ss

    class FakeHuman:
        rng = random.Random(0)
        def pause(self, *a): pass
        def sleep(self, t): pass
    opened = []
    monkeypatch.setattr(ss, "search_posts", lambda page, kw, n, human=None: HITS)
    monkeypatch.setattr(sf, "open_from_search", lambda page, h, human, read=True, read_base=8: (
        opened.append(h.post_id) or RawPost(post_id=h.post_id, url="", title=h.title, body="1、自我介绍")))
    monkeypatch.setattr(sf, "close_note", lambda page, human: None)
    monkeypatch.setattr(sf, "download_images", lambda page, raw, d, human=None: [])

    class Page: _mianjin_human = FakeHuman()
    pf = ingest_pipeline.Prefilter(llm=FakeLLM(_fake), system_prompt="sys", policy=policies().prefilter, audit_quota=0)
    r = ingest_pipeline.scrape_keyword(Page(), store, "Kimi AI产品 面经", 2, 20, (0, 0), lambda m: None, pf)
    assert opened == ["p0", "p5"] and r.new == 2 and r.complete is False
    rows = {c.post_id: c for c in store.card_decisions()}
    assert len(rows) == len(HITS) and rows["p0"].clicked and not rows["p2"].clicked
    assert rows["p1"].source == "rule" and rows["p2"].label == "非面经"
