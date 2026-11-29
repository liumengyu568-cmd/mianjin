"""抓取队列：用假浏览器会话 / 假抓取函数验证轮次、上限、风控暂停、自动归库。"""
from contextlib import contextmanager

from agents.ingest_pipeline import KeywordResult
from agents.scrape_queue import ScrapeQueue
from infra.browser import BlockedError
from infra.settings import policies


@contextmanager
def fake_session(headless, log):
    yield "page"


def make_queue(store, results, builds):
    def kw_fn(page, store, kw, limit, per_kw, delay, log, **kw_args):
        r = results[kw]
        if isinstance(r, Exception):
            raise r
        new = min(r, limit)
        return KeywordResult(kw, found=20, new=new, complete=new == r)

    def build_fn(mode, log):
        builds.append(mode)
        return {"status": {}}
    q = ScrapeQueue(store, policies(), build_fn=build_fn, session_fn=fake_session, keyword_fn=kw_fn,
                    sleep_fn=lambda t: None)
    q.update_settings(round_limit=10, ocr=False)
    store.set_setting("scrape_queue", {**q.settings, "cooldown_until": ""})
    return q


def test_round_limit_and_continue(store):
    builds = []
    q = make_queue(store, {"A": 6, "B": 8, "C": 1}, builds)
    assert q.enqueue(["A", "B", "C", "A"]) == 3          # 重复关键词不重复入队
    r1 = q.run_round()
    assert r1["new"] == 10 and builds == ["auto"]
    st = {t.keyword: (t.status, t.new) for t in store.tasks()}
    assert st == {"A": ("done", 6), "B": ("queued", 4), "C": ("queued", 0)}
    q.run_round()
    st = {t.keyword: t.status for t in store.tasks()}
    assert st == {"A": "done", "B": "done", "C": "done"}


def test_blocked_pauses_queue(store):
    q = make_queue(store, {"A": 2, "B": BlockedError("captcha_detected"), "C": 1}, [])
    q.enqueue(["A", "B", "C"])
    q.run_round()
    st = {t.keyword: t.status for t in store.tasks()}
    assert st == {"A": "done", "B": "queued", "C": "queued"}
    assert q.settings["paused"] and "风控" in q.settings["pause_reason"]
    assert q.snapshot()["state"] == "paused"
    q.resume()
    assert not q.settings["paused"]


def test_failed_task_and_retry(store):
    q = make_queue(store, {"A": RuntimeError("boom"), "B": 1}, [])
    q.enqueue(["A", "B"])
    q.run_round()
    a = next(t for t in store.tasks() if t.keyword == "A")
    assert a.status == "failed" and "boom" in a.note
    q.retry(a.id)
    assert store.next_task().keyword == "A"


def test_no_build_when_nothing_new(store):
    builds = []
    q = make_queue(store, {"A": 0}, builds)
    q.enqueue(["A"])
    q.run_round()
    assert builds == []


def test_blocked_sets_cooldown_and_gate(store):
    from datetime import datetime
    q = make_queue(store, {"A": BlockedError("captcha_detected")}, [])
    q.enqueue(["A"])
    q.run_round()
    reason, until = q.gate()
    assert reason == "cooldown" and until > datetime.now()
    q.clear_cooldown()
    assert q.gate(datetime.now().replace(hour=12))[0] in (None, "daily_cap")


def test_gate_off_hours_and_daily_cap(store):
    from datetime import datetime
    from domain.models import CardDecision
    q = make_queue(store, {}, [])
    assert q.gate(datetime.now().replace(hour=3))[0] == "off_hours"
    store.record_cards([CardDecision(post_id=f"p{i}", keyword="A", clicked=True) for i in range(80)])
    assert q.gate(datetime.now().replace(hour=12))[0] == "daily_cap"
