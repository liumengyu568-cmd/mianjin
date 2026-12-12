import json
from pathlib import Path
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from api import routes_jam
from infra.competitor_runner import JamService, JamError, atomic

RID='2026-12-03_test'


def test_coverage_block_explains_sources_and_requires_explicit_choice(jam):
    service, path, calls = jam
    m = json.loads((path/'manifest.json').read_text())
    m['stages']['prepare'] = {'status': 'blocked', 'error': '覆盖率低于 85%'}
    atomic(path/'manifest.json', m)
    atomic(path/'scan.json', {'summary': {'source_count': 57, 'updated_source_count': 10,
                                         'no_update_source_count': 22},
                              'unconfirmed_sources': [{'source_name': 'X', 'source_type': 'x',
                                                       'error': '访问失败'}]})
    row = service.listing()['runs'][0]
    assert row['coverage_blocked'] and row['coverage']['confirmed'] == 32
    assert row['coverage']['failed_sources'][0]['error'] == '访问失败'
    with pytest.raises(JamError, match='不会重新扫描'):
        service.start('resume', RID)
    assert calls == []
    service.start('resume', RID, force=True)
    assert calls == [('resume', RID, True)]

@pytest.fixture
def jam(tmp_path, monkeypatch):
    s=JamService(tmp_path)
    p=tmp_path/'runs'/RID;p.mkdir(parents=True)
    stages={k:{'status':'done'} for k in ['scan','prepare','triage','judge','assemble']}
    atomic(p/'manifest.json',{'date':'2026-12-03','stages':stages})
    records=[];items=[]
    for cid,key,decision,body in [('a','same','selected','正文'),('b','same','pending','支持来源'),('c','bad','pending',''),('d','extra','dropped','完整正文')]:
        records.append({'candidate_id':cid,'event_key':key,'decision':decision,'title':cid,'url':'https://example.test/'+cid})
        items.append({'url':'https://example.test/'+cid,'content_status':'success','page_content':body})
    atomic(p/'decisions.json',{'decisions':records})
    atomic(p/'scan.json',{'items':items})
    calls=[]
    monkeypatch.setattr(s,'launch',lambda *args: calls.append(args) or {'status':'running'})
    return s,p,calls


def test_review_groups_sources_and_preserves_selection(jam):
    s,p,calls=jam
    d=s.review(RID)
    assert len(d['groups'])==3 and d['selected']==['same']
    assert len(d['groups'][0]['sources'])==2
    s.save_selection(RID,['extra'],d['revision'])
    assert s.review(RID)['selected']==['extra']
    assert not calls and not (p/'review.json').exists()
    s.save_selection(RID,['extra'],d['revision'],True)
    submission=json.loads((p/'review.submission.json').read_text())
    assert {e['event_key']:e['human'] for e in submission['events']}=={'same':'drop','bad':'skip','extra':'add'}
    assert calls==[('review',RID)]


def test_invalid_stale_and_unread_selections_rejected(jam):
    s,p,calls=jam;rev=s.review(RID)['revision']
    for keys,version in [(['bad'],rev),(['missing'],rev),(['same'],'stale')]:
        with pytest.raises(JamError):s.save_selection(RID,keys,version,True)
    assert not calls
    for rid in ['../../etc','2026-12-03_../../x','missing']:
        with pytest.raises(JamError):s.run_dir(rid)


def test_draft_is_not_published_and_stale_edit_rejected(jam):
    s,p,calls=jam
    m=json.loads((p/'manifest.json').read_text());m['stages'].update({k:{'status':'done'} for k in ['review','write','check']});atomic(p/'manifest.json',m)
    atomic(p/'final.md','2026 年 12 月 3 日飞书 Office 竞对动态追踪更新包括：\n正文')
    assert s.listing()['runs'][0]['status']=='draft'
    with pytest.raises(JamError):s.news(RID)
    d=s.draft(RID);assert '飞书' not in d['text']
    saved=s.save_draft(RID,d['text']+'修改',d['revision'])
    with pytest.raises(JamError):s.save_draft(RID,'覆盖',d['revision'])
    s.save_draft(RID,d['text']+'修改',saved['revision'],True)
    assert calls==[('finalize',RID)]
    m['stages']['finalize']={'status':'done'};atomic(p/'manifest.json',m)
    atomic(p/'news.json',{'items':[]})
    assert s.news(RID)['heading']=='Agent竞对动态追踪'
    with pytest.raises(JamError):s.save_draft(RID,'修改',saved['revision'])


def test_duplicate_and_concurrent_mutations_are_blocked(jam,monkeypatch):
    s,p,calls=jam;d=s.review(RID)
    monkeypatch.setattr(s,'job',lambda:{'status':'running'})
    with pytest.raises(JamError):s.save_selection(RID,d['selected'],d['revision'],True)
    assert not calls
    monkeypatch.setattr(s,'job',lambda:{})
    m=json.loads((p/'manifest.json').read_text());m['stages']['review']={'status':'done'};atomic(p/'manifest.json',m)
    with pytest.raises(JamError):s.save_selection(RID,d['selected'],d['revision'],True)


def test_api_review_and_error_responses(jam,monkeypatch):
    s,p,calls=jam;monkeypatch.setattr(routes_jam,'service',s)
    app=FastAPI();app.include_router(routes_jam.router,prefix='/api')
    with TestClient(app) as c:
        d=c.get(f'/api/jam/runs/{RID}/review').json()
        assert c.put(f'/api/jam/runs/{RID}/review',json={'selected':['same'],'revision':d['revision']}).status_code==200
        assert c.put(f'/api/jam/runs/{RID}/review',json={'selected':['bad'],'revision':d['revision'],'confirm':True}).status_code==400
        assert c.get(f'/api/jam/runs/{RID}/news').status_code==404
        assert c.post('/api/jam/scan').status_code==409


def test_public_archive_only_contains_published_items_sorted_by_date(jam, monkeypatch):
    s, p, _ = jam
    # A pending run may already have an exported file; it must stay private.
    atomic(p/'news.json', {'items': [{'title': 'pending secret', 'company': 'OpenAI'}]})
    for date, company in [('2026-11-24', 'OpenAI'), ('2026-12-06', 'Google')]:
        folder = s.root/'runs'/f'{date}_published'
        atomic(folder/'manifest.json', {'date': date, 'stages': {'finalize': {'status': 'done'}}})
        atomic(folder/'news.json', {'items': [{'title': company+' news', 'company': company,
                                             'summary': 'Original text', 'links': []}]})
    monkeypatch.setattr(routes_jam, 'service', s)
    app = FastAPI(); app.include_router(routes_jam.router, prefix='/api')
    with TestClient(app) as client:
        response = client.get('/api/jam/archive')
    assert response.status_code == 200
    data = response.json()
    assert set(data) == {'items'}
    assert [x['date'] for x in data['items']] == ['2026-12-06', '2026-11-24']
    assert [x['company'] for x in data['items']] == ['Google', 'OpenAI']
    assert all(x['summary'] == 'Original text' for x in data['items'])
