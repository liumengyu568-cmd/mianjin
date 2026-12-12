"""Filesystem-backed jam runs. Web operations are serialized and revision checked."""
from __future__ import annotations
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from infra.settings import ROOT

COMPETITOR = ROOT / 'competitor'


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    tmp.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=2))
    tmp.replace(path)


def revision(text):
    return hashlib.sha256(text.encode()).hexdigest()


class JamError(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


class JamService:
    def __init__(self, root=COMPETITOR):
        self.root = Path(root)

    @contextmanager
    def lock(self):
        path = self.root / 'state/web.lock'
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('a') as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    def run_dir(self, rid):
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}_[a-zA-Z0-9_-]+', rid):
            raise JamError('无效的运行编号', 400)
        p = self.root / 'runs' / rid
        if not (p / 'manifest.json').is_file() or p.resolve().parent != (self.root / 'runs').resolve():
            raise JamError('找不到这期记录', 404)
        return p

    def job(self):
        j = read_json(self.root / 'state/web-job.json', {})
        if j.get('status') == 'running':
            try:
                try:
                    ended, _ = os.waitpid(j['pid'], os.WNOHANG)
                except ChildProcessError:
                    ended = 0
                if ended:
                    raise ProcessLookupError
                os.kill(j['pid'], 0)
            except (ProcessLookupError, KeyError):
                j = {**j, 'status': 'failed', 'error': '任务已中断，可重新继续'}
        return j

    def idle(self):
        if self.job().get('status') == 'running':
            raise JamError('正在处理上一项任务，请稍候')

    def manifest(self, rid):
        return read_json(self.run_dir(rid) / 'manifest.json')

    def status(self, m):
        stages = m.get('stages', {})
        if stages.get('finalize', {}).get('status') == 'done': return 'published'
        if any(s.get('status') in ('failed', 'blocked') for s in stages.values()): return 'failed'
        if stages.get('write', {}).get('status') == 'done': return 'draft'
        if stages.get('assemble', {}).get('status') == 'done' and stages.get('review', {}).get('status') != 'done': return 'review'
        return 'processing'

    def listing(self):
        runs = []
        for p in sorted((self.root / 'runs').glob('*/manifest.json'), reverse=True):
            m = read_json(p)
            status = self.status(m)
            blocked = m.get('stages', {}).get('prepare', {}).get('status') == 'blocked'
            scan = read_json(p.parent / 'scan.json', {}) if blocked else {}
            summary = scan.get('summary', {})
            total = summary.get('source_count', 0)
            confirmed = summary.get('updated_source_count', 0) + summary.get('no_update_source_count', 0)
            runs.append({'id': p.parent.name, 'date': m['date'], 'status': status,
                         'coverage_blocked': blocked,
                         'coverage': {'confirmed': confirmed, 'total': total,
                                      'generated_at': scan.get('generated_at'),
                                      'failed_sources': [{'name': s.get('source_name', s.get('source_id', '未知来源')),
                                                          'type': s.get('source_type'),
                                                          'error': s.get('error') or '未能确认更新状态'}
                                                         for s in scan.get('unconfirmed_sources', [])]} if blocked else None,
                         'has_draft': (p.parent / 'final.md').exists(),
                         'error': next((s.get('error') for s in m.get('stages', {}).values() if s.get('error')), ''),
                         'warnings': m.get('warnings', [])})
        return {'runs': runs, 'job': self.job(), 'baseline': (self.root / 'state/state.json').exists()}

    def review(self, rid):
        p = self.run_dir(rid)
        m = self.manifest(rid)
        if m.get('stages', {}).get('assemble', {}).get('status') != 'done':
            raise JamError('筛选尚未完成')
        raw = (p / 'decisions.json').read_text()
        decisions = json.loads(raw)
        scan = read_json(p / 'scan.json', {})
        bodies = {x['url']: x for x in scan.get('items', [])}
        groups = {}
        rank = {'selected': 0, 'pending': 1, 'dropped': 2}
        for r in decisions['decisions']:
            key = r.get('event_key') or r['candidate_id']
            g = groups.setdefault(key, {'key': key, 'title': r.get('cn_title') or r['title'],
                'decision': r['decision'], 'reason': r.get('reason', ''), 'sources': [], 'ids': [], 'selectable': False})
            if rank[r['decision']] < rank[g['decision']]:
                g.update(decision=r['decision'], title=r.get('cn_title') or r['title'], reason=r.get('reason', ''))
            body = bodies.get(r.get('url'), {})
            usable = body.get('content_status') in ('success', 'partial') and bool(body.get('page_content', '').strip())
            g['selectable'] |= usable
            g['ids'].append(r['candidate_id'])
            g['sources'].append({'url': r.get('url', ''), 'title': r.get('source') or '来源',
                'available': bool(usable), 'error': body.get('content_error') or body.get('error') or ('正文未获取' if not usable else '')})
        groups = sorted(groups.values(), key=lambda g: rank[g['decision']])
        saved = read_json(p / 'review.selection.json')
        existing = read_json(p / 'review.json')
        selected = [e['event_key'] for e in existing['events'] if e['human'] in ('keep', 'add')] if existing else [g['key'] for g in groups if g['decision'] == 'selected' and g['selectable']]
        rev = revision(raw)
        if saved and saved.get('revision') == rev: selected = saved['selected']
        return {'id': rid, 'date': m['date'], 'revision': rev, 'groups': groups, 'selected': selected,
                'status': self.status(m), 'warnings': m.get('warnings', [])}

    def save_selection(self, rid, selected, rev, confirm=False):
        with self.lock():
            self.idle()
            data = self.review(rid)
            if data['status'] != 'review': raise JamError('此轮筛选已提交，不能重复生成；请继续校稿')
            if data['revision'] != rev: raise JamError('候选已更新，请刷新后重新确认')
            keys = set(selected)
            known = {g['key']: g for g in data['groups']}
            if keys - known.keys(): raise JamError('包含不存在的事件', 400)
            if any(not known[k]['selectable'] for k in keys): raise JamError('所选事件缺少可用正文，无法撰写', 400)
            p = self.run_dir(rid)
            atomic(p / 'review.selection.json', {'revision': rev, 'selected': sorted(keys)})
            if not confirm: return {'saved': True}
            events = []
            for g in data['groups']:
                chosen = g['key'] in keys
                human = ('add' if g['decision'] == 'dropped' else 'keep') if chosen else ('drop' if g['decision'] == 'selected' else 'skip')
                events.append({'event_key': g['key'], 'candidate_ids': g['ids'], 'agent': g['decision'], 'human': human})
            submission = {'run_id': rid, 'reviewed_at': datetime.now(timezone.utc).isoformat(), 'events': events, 'missed_check': 'none'}
            atomic(p / 'review.submission.json', submission)
            return self.launch('review', rid)

    def draft(self, rid):
        p = self.run_dir(rid)
        if self.status(self.manifest(rid)) not in ('draft', 'failed', 'published') or not (p / 'final.md').exists():
            raise JamError('初稿尚未生成')
        text = (p / 'final.md').read_text()
        # Brand historical documents in the UI, while leaving source evidence untouched.
        text = text.replace('飞书 Office 竞对动态追踪', 'Agent竞对动态追踪')
        return {'id': rid, 'date': self.manifest(rid)['date'], 'text': text, 'revision': revision(text),
                'status': self.status(self.manifest(rid)), 'checks': read_json(p / 'checks.json', {})}

    def save_draft(self, rid, text, rev, finalize=False):
        with self.lock():
            self.idle()
            old = self.draft(rid)
            if old['status'] == 'published': raise JamError('这期已经定稿')
            if rev != old['revision']: raise JamError('稿件已在其他页面更新，请刷新后重试')
            if not text.strip() or len(text) > 200000: raise JamError('稿件不能为空或超过 20 万字', 400)
            atomic(self.run_dir(rid) / 'final.md', text)
            if finalize: return self.launch('finalize', rid)
            return {'saved': True, 'revision': revision(text)}

    def news(self, rid):
        p = self.run_dir(rid)
        if self.status(self.manifest(rid)) != 'published': raise JamError('这期尚未定稿', 404)
        news = read_json(p / 'news.json')
        if not news: raise JamError('日报尚未导出', 404)
        news['heading'] = 'Agent竞对动态追踪'
        return news

    def archive(self):
        """Public reading data only: no pending runs or production diagnostics."""
        items = []
        for path in (self.root / 'runs').glob('*/manifest.json'):
            manifest = read_json(path)
            if self.status(manifest) != 'published':
                continue
            news = read_json(path.parent / 'news.json', {})
            for item in news.get('items', []):
                items.append({**item, 'run_id': path.parent.name,
                              'date': item.get('date') or manifest['date'],
                              'company': (item.get('company') or '其他').strip() or '其他'})
        items.sort(key=lambda item: (item['date'], item['run_id']), reverse=True)
        return {'items': items}

    def start(self, command, rid=None, force=False):
        with self.lock():
            self.idle()
            if rid:
                m = self.manifest(rid)
                if self.status(m) == 'published': raise JamError('这期已经定稿')
                if command == 'resume' and not force and m.get('stages', {}).get('prepare', {}).get('status') == 'blocked':
                    raise JamError('本期因来源覆盖率不足暂停。继续不会重新扫描；请重新扫描今日动态，或明确接受本期来源不完整。')
            if command == 'scan' and not (self.root / 'state/state.json').exists():
                raise JamError('请先初始化扫描基线')
            return self.launch(command, rid, force)

    def launch(self, command, rid=None, force=False):
        """Called while holding lock. Worker survives closing the browser/server."""
        if not (self.root / 'node_modules/tsx/dist/cli.mjs').exists():
            raise JamError('竞对模块依赖未安装，请在 competitor 中运行 npm ci', 503)
        job = {'id': uuid.uuid4().hex, 'command': command, 'run_id': rid, 'force': force,
               'status': 'running', 'started_at': datetime.now(timezone.utc).isoformat()}
        path = self.root / 'state/web-job.json'
        atomic(path, job)
        log = (self.root / 'state/web-worker.log').open('a')
        try:
            proc = subprocess.Popen([sys.executable, str(ROOT / 'scripts/jam_worker.py'), str(self.root)],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
        except Exception:
            atomic(path, {**job, 'status': 'failed', 'error': '无法启动竞对任务'})
            raise
        finally:
            log.close()
        job['pid'] = proc.pid
        atomic(path, job)
        return job
