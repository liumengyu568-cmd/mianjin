"""添加关注公司：识别、关注、进度与状态、插图分配、每日补烤、队列里的凑够即停。"""
import json
from contextlib import contextmanager
from datetime import date, datetime, timedelta

from agents.follow import FollowService, company_id_for, pick_art
from agents.ingest_pipeline import KeywordResult
from agents.scrape_queue import ScrapeQueue
from api.content import build_content, load_assets
from domain.models import Event, Post, PostStatus
from infra.llm import FakeLLM
from infra.settings import aliases, policies
from skills.core_company_identify import bake_keywords
from skills.core_normalizer import Normalizer

BUILTIN = [{"id": "kimi", "name": "KIMI", "aliases": ["kimi", "月之暗面"]}]
POOL = [{"image": "/fe-assets/pool/a.png", "artCrops": [[0, 0, 10, 10], [10, 0, 10, 10]], "artSize": [20, 10]},
        {"image": "/fe-assets/pool/b.png", "artCrops": [[0, 0, 10, 10], [10, 0, 10, 10]], "artSize": [20, 10]}]


def svc(store, llm_out=None):
    llm = FakeLLM(lambda s, u: llm_out) if llm_out else None
    return FollowService(store, Normalizer(aliases()), llm, None, builtin=BUILTIN, art_pool=POOL)


def add_post(store, pid, cid, status=PostStatus.INDEXED):
    with store.session() as s:
        s.add(Post(post_id=pid, title=pid, status=status, crawl_time=datetime.now()))
        s.add(Event(event_id=pid + "-E1", post_id=pid, company_id=cid, company_raw="米可世界"))
        s.commit()


def test_identify_exists_and_confirm(store):
    f = svc(store, json.dumps({"is_company": True, "candidates": [
        {"name": "米可世界", "aliases": ["MiKO World", "米可世界"], "note": "示例公司"}]}, ensure_ascii=False))
    assert f.identify("月之暗面")["status"] == "exists"           # 内置别名
    r = f.identify(" 米可世界 ")
    assert r["status"] == "confirm" and r["candidates"][0]["name"] == "米可世界"
    assert r["candidates"][0]["aliases"] == ["MiKO World"]         # 去掉与标准名重复的写法
    assert f.identify("")["status"] == "invalid"


def test_identify_without_llm_falls_back(store):
    r = svc(store).identify("米可世界")
    assert r["status"] == "confirm" and r["candidates"][0]["name"] == "米可世界"


def test_progress_counts_canonical_and_legacy_events_once(store):
    f = svc(store)
    result = f.follow('DeepSeek', ['深度求索'])
    cid = result['company']['id']
    add_post(store, 'canonical', 'deepseek')
    add_post(store, 'legacy', cid)
    assert f.progress(cid) == (2, 5)
    store.hide_post('canonical')
    assert f.progress(cid) == (1, 5)


def test_follow_enqueues_and_status(store):
    f = svc(store)
    r = f.follow("米可世界", ["MiKO"])
    cid = company_id_for("米可世界")
    assert r["status"] == "baking" and r["company"]["id"] == cid
    tasks = store.tasks(["queued"])
    assert [t.keyword for t in tasks] == bake_keywords("米可世界", ["MiKO"])
    assert all(t.company_id == cid and t.priority == 10 for t in tasks)
    assert f.normalizer.normalize_company("MiKO") == cid           # 之后切块能归一到它
    first_art = f.status(cid)["art"]["image"]
    assert first_art in {a["image"] for a in POOL}
    # 关注第二家公司 → 分到没用过的插图
    f.follow("另一家公司", [])
    assert f.status(company_id_for("另一家公司"))["art"]["image"] != first_art
    # 先上架：入库 1 篇就出现在内容里
    add_post(store, "p1", cid)
    c = build_content(store, BUILTIN, follow=f)
    entry = next(x for x in c["companies"] if x["id"] == cid)
    assert entry["bake"]["done"] == 1 and entry["bake"]["status"] == "baking" and entry["artCrops"]
    assert load_assets(c)[f"illustration-{cid}"] == first_art
    # 不在烤、7 天内 → waiting；凑够 → ready
    for t in store.tasks(["queued"]):
        store.update_task(t.id, status="done")
    assert f.status(cid)["status"] == "waiting"
    for i in range(2, 6):
        add_post(store, f"p{i}", cid)
    assert f.status(cid)["status"] == "ready"


def test_unfollow_cancels_tasks(store):
    f = svc(store)
    f.follow("米可世界", [])
    cid = company_id_for("米可世界")
    f.unfollow(cid)
    assert not store.tasks(["queued"]) and f.statuses() == []
    assert f.identify("米可世界")["status"] == "confirm"           # 取消后可以重新关注
    f.follow("米可世界", [])
    assert f.statuses()[0]["id"] == cid


def test_daily_top_up(store):
    f = svc(store)
    f.follow("米可世界", [])
    cid = company_id_for("米可世界")
    for t in store.tasks(["queued"]):
        store.update_task(t.id, status="done")
    assert f.daily_top_up(date.today()) == 0                       # 今天已经烤过
    assert f.daily_top_up(date.today() + timedelta(days=1)) == 1   # 明天补烤
    assert f.daily_top_up(date.today() + timedelta(days=1)) == 0   # 同一天只查一次
    for t in store.tasks(["queued"]):
        store.update_task(t.id, status="done")
    f._checked_on = None
    assert f.daily_top_up(date.today() + timedelta(days=8)) == 0   # 超过 7 天不再补


def test_queue_stops_when_enough(store):
    f = svc(store)
    f.follow("米可世界", [])
    cid = company_id_for("米可世界")
    calls = []

    @contextmanager
    def session(headless, log):
        yield "page"

    def kw(page, store_, keyword, limit, per_kw, delay, log, **k):
        calls.append((keyword, limit))
        for i in range(min(limit, 3)):
            add_post(store, f"{keyword}-{i}", cid)                  # 假设抓到即入库
        return KeywordResult(keyword, found=10, new=min(limit, 3), complete=True)

    q = ScrapeQueue(store, policies(), session_fn=session, keyword_fn=kw, sleep_fn=lambda t: None)
    q.follow = f
    store.set_setting("scrape_queue", {**q.settings, "ocr": False, "auto_build": False, "cooldown_until": ""})
    q.run_round()
    assert calls[0][1] == 10                                       # 目标 5 篇 → 最多点开 10 次
    assert len(calls) == 2                                         # 第二个词后已凑够 6 篇，其余词直接结束
    assert all(t.status == "done" for t in store.tasks())


def test_pick_art():
    assert pick_art([], []) == {}
    assert pick_art(POOL, ["/fe-assets/pool/a.png"])["image"] == "/fe-assets/pool/b.png"
    assert pick_art(POOL, ["/fe-assets/pool/a.png", "/fe-assets/pool/b.png", "/fe-assets/pool/b.png"])["image"] == "/fe-assets/pool/a.png"


def test_pair_pool_persistence_and_backfill(store, monkeypatch):
    from agents.follow import backfill_art, load_art_pool
    from domain.models import Company
    from infra.settings import ROOT
    pool = load_art_pool()
    assert len(pool) == 8
    assert len({url for a in pool for url in a['images']}) == 16
    for a in pool:
        assert len(a['images']) == 2
        for url in a['images']:
            assert (ROOT / 'web/assets' / url.removeprefix('/fe-assets/')).is_file()
    # 可控随机源：证明同样少使用时确实经过随机选择。
    monkeypatch.setattr('agents.follow.random.choice', lambda choices: choices[-1])
    assert pick_art(pool, []) == pool[-1]
    assert pick_art(pool, [pool[-1]['id']]) == pool[-2]
    cid = company_id_for('DeepSeek')
    store.save_company(Company(id=cid, name='DeepSeek', art='{}'))
    assert backfill_art(store, pool) == 1
    saved = store.get_company(cid).art
    assert backfill_art(store, pool) == 0
    assert not store.tasks()
    f = FollowService(store, Normalizer(aliases()), None, art_pool=pool)
    entry = next(c for c in build_content(store, [], f)['companies'] if c['id'] == cid)
    assert entry['artImages'] == json.loads(saved)['images']
    f.unfollow(cid)
    f.follow('DeepSeek', [])
    assert store.get_company(cid).art == saved
    FollowService(store, Normalizer(aliases()), None, art_pool=pool)
    assert store.get_company(cid).art == saved
