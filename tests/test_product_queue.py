from pathlib import Path
import sys


def test_priority_queue_is_idempotent_and_preserves_pause(store):
    scripts = Path(__file__).resolve().parents[1] / 'scripts'
    sys.path.insert(0, str(scripts))
    from prioritize_product_queue import prioritize
    store.enqueue(['DeepSeek 面经', 'Kimi AI战略 面经', 'Kimi AI产品 面经'])
    store.set_setting('scrape_queue', {'paused': True, 'pause_reason': 'captcha_detected'})
    prioritize(store.path)
    prioritize(store.path)
    tasks = store.tasks(['queued'])
    assert len(tasks) == 3
    assert store.next_task().keyword == 'MiniMax AI产品 面经'
    assert store.next_task(exclude={store.next_task().id}).keyword == '百度 AI产品 面经'
    assert all('产品' in t.keyword for t in tasks)
    assert store.get_setting('scrape_queue', {})['paused'] is True
