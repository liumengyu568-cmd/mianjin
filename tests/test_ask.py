import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from api import routes_ask as ra, routes_notes as rn
from api.content import post_payload
from agents.rag_search_agent import run
from agents.rag_state import SearchState

@pytest.fixture
def env(deps, monkeypatch):
    monkeypatch.setattr(ra, 'get_deps', lambda: deps)
    monkeypatch.setattr(rn, 'get_deps', lambda: deps)
    monkeypatch.setattr(ra, 'launch', lambda r, d: ra.execute(r.id, d))
    return deps

def test_home_persistence(env):
    record = ra.create_ask(ra.AskIn(query='Kimi'))
    got = ra.get_ask(record['id'])
    assert got['status'] == 'done'
    assert got['result']['answer']['blocks']
    assert got['result']['posts']
    assert ra.list_asks()[0]['id'] == record['id']
    assert got['note_id'] is None

def test_selection_validation_and_scope(env):
    post = env.store.posts_in_status('indexed')[0]
    payload = post_payload(env.store, post)
    quote = payload['questions'][0]
    selection = rn.NoteIn(postId=post.post_id, companyId='kimi', block='questions:0',start=0,end=len(quote),quote=quote)
    r = ra.create_ask(ra.AskIn(query='相关面经涉及哪些细节？',selection=selection))
    got = ra.get_ask(r['id'])
    assert got['context']['quote'] == quote
    assert got['note_id']
    assert got['scope'] == 'all'
    assert rn.get_notes()[0]['note'] == ''
    assert got['result']['conditions']['company_ids'] == []
    selection.quote = '伪造原文'
    with pytest.raises(HTTPException):
        ra.create_ask(ra.AskIn(query='怎么准备',selection=selection))

def test_error_and_retry(env, monkeypatch):
    original = ra.run
    monkeypatch.setattr(ra, 'run', lambda *args: (_ for _ in ()).throw(RuntimeError('secret')))
    r = ra.create_ask(ra.AskIn(query='Kimi'))
    got = ra.get_ask(r['id'])
    assert got['status'] == 'error' and 'secret' not in got['error']
    monkeypatch.setattr(ra, 'run', original)
    ra.retry(r['id'])
    import time
    for _ in range(100):
        if ra.get_ask(r['id'])['status'] not in ('pending', 'running'): break
        time.sleep(.02)
    assert ra.get_ask(r['id'])['status'] == 'done'
    assert len(ra.list_asks()) == 1

def test_blank_and_scope(env):
    with pytest.raises(ValidationError): ra.AskIn(query='  ')
    with pytest.raises(HTTPException): ra.create_ask(ra.AskIn(query='问题',scope='company'))
    with pytest.raises(HTTPException): ra.get_ask('missing')

def test_context_does_not_lock_company(env):
    state=run(SearchState(query='类似问题',context={'quote':'Kimi 的项目怎么做？','company_id':'kimi'}),lambda *a, **k:None,env)
    assert not state.filters['company_ids']


def test_http_endpoints(env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    app = FastAPI()
    app.include_router(ra.router, prefix="/api")
    client = TestClient(app)
    assert client.post('/api/v2/asks', json={"query":" "}).status_code == 422
    response = client.post('/api/v2/asks', json={"query":"Kimi", "time_range":"all"})
    assert response.status_code == 200
    aid = response.json()['id']
    record = client.get('/api/v2/asks/' + aid).json()
    assert record['status'] == 'done'
    assert record['result']['answer']['blocks'][0]['citations']
    assert len(client.get('/api/v2/asks').json()) == 1
    assert client.get('/api/v2/asks/missing').status_code == 404
