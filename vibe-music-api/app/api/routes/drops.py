from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.routes.admin import Administrator
from app.db.session import get_session
from app.models import DigitalDrop
from app.schemas.song import ApiModel, Result
from app.services import drops as service
from app.services.auth import locked_user, optional_user_id

router = APIRouter(tags=["digital drops"])
Session = Annotated[AsyncSession, Depends(get_session)]
DropId = Annotated[int, Path(gt=0, le=2**63 - 1)]


class DropCreate(ApiModel):
    title: str = Field(min_length=1, max_length=120)
    subtitle: str | None = Field(default=None, max_length=255)
    album_id: int | None = Field(default=None, gt=0)
    cover_url: str | None = Field(default=None, max_length=255)
    total_stock: int = Field(ge=1, le=100_000)
    starts_at: datetime
    ends_at: datetime


@router.get("/v1/drops")
async def get_drops(request: Request, response: Response, session: Session):
    user_id = await optional_user_id(request, session)
    items = await service.list_drops(session, user_id)
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data=items)


@router.post("/v1/drops/{drop_id}/claim")
async def claim(drop_id: DropId, request: Request, session: Session):
    user = await locked_user(request, session)
    data = await service.claim_drop(
        session, getattr(request.app.state, "redis", None), user_id=user.id, drop_id=drop_id
    )
    return Result(message="抢领成功", data=data)


@router.get("/v1/drops/mine")
async def my_drops(request: Request, response: Response, session: Session):
    user = await locked_user(request, session)
    items = await service.list_user_orders(session, user.id)
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data=items)


@router.post("/admin/drops")
async def admin_create_drop(
    body: DropCreate, admin: Administrator, request: Request, session: Session
):
    now = datetime.now(UTC)
    drop = DigitalDrop(
        album_id=body.album_id,
        title=body.title.strip(),
        subtitle=body.subtitle.strip() if body.subtitle else None,
        cover_url=body.cover_url,
        total_stock=body.total_stock,
        remaining_stock=body.total_stock,
        starts_at=body.starts_at,
        ends_at=body.ends_at,
        created_at=now,
    )
    session.add(drop)
    await session.commit()
    redis = getattr(request.app.state, "redis", None)
    if redis is not None:
        await service.warmup_drop_redis(session, redis, drop)
    return Result(message="创建成功", data={"dropId": drop.id, "totalStock": drop.total_stock})
