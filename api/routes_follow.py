"""添加关注公司接口（单用户 MVP）。

POST   /api/v2/follow/identify   {name}            → exists / confirm（候选）/ invalid
POST   /api/v2/follow            {name, aliases}   → 开始烤制，返回公司状态
GET    /api/v2/follows                             → 所有关注公司的状态与进度
DELETE /api/v2/follow/{id}                         → 取消关注
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from api.deps import get_follow

router = APIRouter(prefix="/v2")


class NameReq(BaseModel):
    name: str


class FollowReq(BaseModel):
    name: str
    aliases: list[str] = []


@router.post("/follow/identify")
def identify(req: NameReq):
    return get_follow().identify(req.name)


@router.post("/follow")
def follow(req: FollowReq):
    try:
        return get_follow().follow(req.name, req.aliases)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/follows")
def follows():
    return get_follow().statuses()


@router.delete("/follow/{cid}")
def unfollow(cid: str):
    try:
        get_follow().unfollow(cid)
    except KeyError:
        raise HTTPException(404, "没有关注这家公司")
    return {"ok": True}
