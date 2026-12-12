"""来点果酱：所有写作必须经过事件确认，日报只暴露已定稿记录。"""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from infra.competitor_runner import JamError, JamService

router = APIRouter(prefix='/jam', tags=['jam'])
service = JamService()


def call(fn, *args, **kwargs):
    try: return fn(*args, **kwargs)
    except JamError as exc: raise HTTPException(exc.status, str(exc))


class Selection(BaseModel):
    selected: list[str] = Field(default_factory=list, max_length=1000)
    revision: str
    confirm: bool = False


class Draft(BaseModel):
    text: str = Field(max_length=200000)
    revision: str
    finalize: bool = False


class Resume(BaseModel):
    force: bool = False


@router.get('/archive')
def archive(): return call(service.archive)


@router.get('/runs')
def runs(): return call(service.listing)


@router.post('/scan')
def scan(): return call(service.start, 'scan')


@router.post('/baseline')
def baseline(): return call(service.start, 'baseline')


@router.get('/runs/{rid}/review')
def review(rid: str): return call(service.review, rid)


@router.put('/runs/{rid}/review')
def selection(rid: str, req: Selection): return call(service.save_selection, rid, req.selected, req.revision, req.confirm)


@router.get('/runs/{rid}/draft')
def draft(rid: str): return call(service.draft, rid)


@router.put('/runs/{rid}/draft')
def save(rid: str, req: Draft): return call(service.save_draft, rid, req.text, req.revision, req.finalize)


@router.get('/runs/{rid}/news')
def news(rid: str): return call(service.news, rid)


@router.post('/runs/{rid}/resume')
def resume(rid: str, req: Resume): return call(service.start, 'resume', rid, req.force)
