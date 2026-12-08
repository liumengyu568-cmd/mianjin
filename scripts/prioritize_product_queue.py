"""Idempotently prioritize MiniMax/Baidu product searches; preserve CAPTCHA pauses."""
import _bootstrap  # noqa: F401
import json
import sqlite3
from datetime import datetime
from infra import settings


def prioritize(db):
    backup = db.parent / 'backups' / ('before-product-queue-' + datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '.db')
    backup.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db) as conn, sqlite3.connect(backup) as copy:
        conn.backup(copy)
        conn.execute('BEGIN IMMEDIATE')
        now = datetime.now().isoformat(' ')
        # Only product-focused searches remain active. Completed history is untouched.
        rows = conn.execute("SELECT id, keyword FROM scrape_tasks WHERE status='queued'").fetchall()
        cancelled = []
        for tid, keyword in rows:
            if '战略' in keyword or '产品' not in keyword:
                conn.execute("UPDATE scrape_tasks SET status='cancelled',note=?,finished_at=? WHERE id=?",
                             ('本轮只抓产品面经，保留历史可重试', now, tid))
                cancelled.append(tid)
        for name, cid in [('MiniMax', 'minimax'), ('百度', 'baidu')]:
            keyword = name + ' AI产品 面经'
            active = conn.execute("SELECT id FROM scrape_tasks WHERE keyword=? AND status IN ('queued','running')", (keyword,)).fetchone()
            if active:
                conn.execute('UPDATE scrape_tasks SET priority=100,company_id=? WHERE id=?', (cid, active[0]))
            else:
                conn.execute("INSERT INTO scrape_tasks (keyword,status,priority,company_id,created_at,found,new,rounds,note) VALUES (?,'queued',100,?,?,0,0,0,?)",
                             (keyword, cid, now, '优先补齐产品面经'))
        conn.commit()
        active = conn.execute("SELECT id,keyword,status,priority FROM scrape_tasks WHERE status IN ('queued','running') ORDER BY priority DESC,id").fetchall()
    return {'backup': str(backup), 'cancelled': cancelled, 'active': active}


if __name__ == '__main__':
    print(json.dumps(prioritize(settings.db_path()), ensure_ascii=False, indent=2))
