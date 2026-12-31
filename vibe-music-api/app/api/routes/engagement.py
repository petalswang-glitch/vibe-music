from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Path, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.schemas.song import Result
from app.services.auth import locked_user
from app.services.redis_features import checkin_today, get_checkin_stats, get_uv

router = APIRouter(prefix="/v1", tags=["engagement"])
Session = Annotated[AsyncSession, Depends(get_session)]
EntityId = Annotated[int, Path(gt=0, le=2**63 - 1)]


@router.post("/checkin")
async def checkin(request: Request, response: Response, session: Session):
    user = await locked_user(request, session)
    data = await checkin_today(getattr(request.app.state, "redis", None), user.id)
    response.headers["Cache-Control"] = "private, no-store"
    msg = "今日已签到" if data["alreadySigned"] else "签到成功"
    return Result(message=msg, data=data)


@router.get("/checkin/stats")
async def checkin_stats(request: Request, response: Response, session: Session):
    user = await locked_user(request, session)
    data = await get_checkin_stats(getattr(request.app.state, "redis", None), user.id)
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data=data)


@router.get("/uv/{entity}/{entity_id}")
async def entity_uv(
    entity: Literal["song", "playlist", "album"],
    entity_id: EntityId,
    request: Request,
):
    count = await get_uv(getattr(request.app.state, "redis", None), entity, entity_id)
    return Result(data={"entity": entity, "entityId": entity_id, "dailyUv": count})
