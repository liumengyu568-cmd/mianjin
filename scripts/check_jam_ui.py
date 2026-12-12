"""Offline browser smoke test: routes all requests to in-process API, never binds a port."""
import _bootstrap
import json
import mimetypes
import shutil
import tempfile
from pathlib import Path
from urllib.parse import urlparse
from fastapi import FastAPI
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright
from api import routes_jam
from api.content import render_index, load_assets, load_catalog
from infra.competitor_runner import JamService
from infra.settings import ROOT

with tempfile.TemporaryDirectory(prefix='mianjin-jam-ui-') as temp:
    work=Path(temp)
    shutil.copytree(ROOT/'competitor/runs',work/'runs')
    service=JamService(work)
    routes_jam.service=service
    # This test never starts scanning or writing.
    service.launch=lambda *args: {'status':'running'}
    app=FastAPI();app.include_router(routes_jam.router,prefix='/api')
    html=(ROOT/'admin_web/jam.html').read_text()
    with TestClient(app) as client, sync_playwright() as p:
        browser=p.chromium.launch(channel='chrome',headless=True)
        page=browser.new_page(viewport={'width':1440,'height':1000})
        errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
        def serve(route):
            req=route.request;path=urlparse(req.url).path
            if path.startswith('/api/jam'):
                result=client.request(req.method,path,content=req.post_data,headers={'Content-Type':'application/json'})
                route.fulfill(status=result.status_code,body=result.content,content_type='application/json');return
            if path=='/':route.fulfill(body=html,content_type='text/html');return
            local=(ROOT/'web/assets'/path.removeprefix('/fe-assets/')) if path.startswith('/fe-assets/') else (ROOT/'admin_web'/path.removeprefix('/admin-static/')) if path.startswith('/admin-static/') else (ROOT/'web_bridge'/path.removeprefix('/bridge/'))
            if (path.startswith('/fe-assets/') or path.startswith('/bridge/') or path.startswith('/admin-static/')) and local.is_file():
                route.fulfill(body=local.read_bytes(),content_type=mimetypes.guess_type(local.name)[0] or 'application/octet-stream');return
            route.fulfill(status=404,body='{}',content_type='application/json')
        page.route('**/*',serve)
        page.goto('http://mianjin.test/#jam')
        page.locator('#jam-view h1').filter(has_text='Agent竞对动态追踪').wait_for()
        assert page.locator('#home').is_hidden()
        page.screenshot(path='/tmp/mianjin-jam-home.png',full_page=True)
        review=next(r for r in service.listing()['runs'] if r['status']=='review')
        page.goto('http://mianjin.test/#jam/review/'+review['id'])
        cb=page.locator('#jam-view input[type=checkbox]:not(:disabled)').first
        cb.wait_for();old=cb.is_checked();cb.click()
        page.get_by_text('选择已保存',exact=True).wait_for()
        page.reload();cb=page.locator('#jam-view input[type=checkbox]:not(:disabled)').first;cb.wait_for();assert cb.is_checked()!=old
        page.screenshot(path='/tmp/mianjin-jam-review.png',full_page=True)
        draft=next(r for r in service.listing()['runs'] if r['status']=='draft')
        page.goto('http://mianjin.test/#jam/draft/'+draft['id'])
        page.get_by_role('button',name='编辑正文',exact=True).click()
        editor=page.get_by_role('textbox',name='Agent竞对动态追踪正文')
        text=editor.input_value()+'\n\n测试保存'
        editor.fill(text);page.get_by_role('button',name='保存草稿',exact=True).click()
        page.get_by_text('草稿已保存',exact=True).wait_for()
        assert service.draft(draft['id'])['text']==text
        page.get_by_role('button',name='预览正文',exact=True).click()
        page.screenshot(path='/tmp/mianjin-jam-draft.png',full_page=True)
        page.set_viewport_size({'width':390,'height':844})
        page.goto('http://mianjin.test/#jam/review/'+review['id'])
        page.locator('#jam-view input[type=checkbox]').first.wait_for()
        assert page.evaluate('document.documentElement.scrollWidth <= window.innerWidth')
        page.screenshot(path='/tmp/mianjin-jam-mobile.png',full_page=True)
        assert not errors, errors
        browser.close()
        print('PASS: entry, selection persistence, draft save, preview, mobile width; no page errors')
