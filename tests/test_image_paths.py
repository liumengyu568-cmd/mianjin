import shutil
import sqlite3
from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from infra import settings
from infra.image_paths import resolve_image_path
from domain.models import Image
from api import routes_post


def test_save_and_serve_after_project_move(store, tmp_path, monkeypatch):
    old = tmp_path/'old-project';image = old/'data/images/post/00.jpg'
    image.parent.mkdir(parents=True);image.write_bytes(b'image bytes')
    monkeypatch.setattr(settings,'ROOT',old)
    store.save_images('post',[Image(post_id='post',idx=0,path=str(image))])
    assert store.get_images('post')[0].path == 'data/images/post/00.jpg'
    new = tmp_path/'cloud-download/mianjin';shutil.copytree(old,new);shutil.rmtree(old)
    monkeypatch.setattr(settings,'ROOT',new)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(routes_post,'get_deps',lambda:SimpleNamespace(store=store))
    app=FastAPI();app.include_router(routes_post.router,prefix='/api')
    with TestClient(app) as client:
        assert client.get('/api/image/post/0').content==b'image bytes'
        assert client.get('/api/image/post/1').status_code==404
    with pytest.raises(ValueError):resolve_image_path('../outside.jpg')


def test_ocr_uses_project_root_not_cwd(store,tmp_path,monkeypatch):
    from agents.ingest_pipeline import _ocr
    from infra import ocr
    root=tmp_path/'project';p=root/'data/images/p/00.jpg';p.parent.mkdir(parents=True);p.write_bytes(b'content')
    monkeypatch.setattr(settings,'ROOT',root);monkeypatch.chdir(tmp_path)
    store.save_images('p',[Image(post_id='p',idx=0,path=str(p))])
    seen=[]
    monkeypatch.setattr(ocr,'is_content_image',lambda path,policy:(True,500,500))
    ctx=SimpleNamespace(store=store,policies=SimpleNamespace(ocr=None),ocr_fn=lambda path,idx:seen.append(path) or [])
    _ocr(ctx,SimpleNamespace(post_id='p'))
    assert seen==[p]
    assert store.get_images('p')[0].path=='data/images/p/00.jpg'


def test_migration_backup_and_missing_file_rollback(tmp_path):
    import sys
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
    from migrate_image_paths import migrate
    root=tmp_path/'project';root.mkdir();image=root/'data/images/p/00.jpg';image.parent.mkdir(parents=True);image.write_bytes(b'x')
    db=root/'data/mianjin.db'
    with sqlite3.connect(db) as c:
        c.execute('CREATE TABLE images (post_id TEXT, idx INTEGER, path TEXT)')
        c.execute('INSERT INTO images VALUES (?,?,?)',('p',0,str(image)))
    result=migrate(db,root)
    assert result['changed']==1
    with sqlite3.connect(result['backup']) as c:assert c.execute('SELECT path FROM images').fetchone()[0]==str(image)
    with sqlite3.connect(db) as c:assert c.execute('SELECT path FROM images').fetchone()[0]=='data/images/p/00.jpg'
    assert migrate(db,root)['changed']==0
    with sqlite3.connect(db) as c:c.execute('INSERT INTO images VALUES (?,?,?)',('p',1,str(root/'missing.jpg')))
    with pytest.raises(FileNotFoundError):migrate(db,root)
    with sqlite3.connect(db) as c:assert c.execute('SELECT path FROM images WHERE idx=1').fetchone()[0]==str(root/'missing.jpg')
