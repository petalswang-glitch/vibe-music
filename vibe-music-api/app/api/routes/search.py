from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.schemas.search import (
    HotSearchResponse,
    SearchSort,
    SearchType,
    SuggestResponse,
    UnifiedSearchResponse,
)
from app.schemas.song import Result
from app.services.auth import optional_user_id
from app.services.favorite import mark_songs
from app.services.search import hot_search, suggest_search, unified_search

router = APIRouter(prefix="/v1/search", tags=["search"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=Result[UnifiedSearchResponse])
async def search(
    request: Request,
    response: Response,
    session: Session,
    q: Annotated[str, Query(max_length=100)] = "",
    type: Annotated[SearchType, Query()] = "all",
    sort: Annotated[SearchSort, Query()] = "relevance",
    page_num: Annotated[int, Query(alias="pageNum", ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=50)] = 20,
):
    user_id = await optional_user_id(request, session)
    data = await unified_search(
        session,
        q=q,
        search_type=type,
        sort=sort,
        page_num=page_num,
        page_size=page_size,
        user_id=user_id,
        redis=getattr(request.app.state, "redis", None),
    )
    if data.songs.items:
        await mark_songs(session, user_id, data.songs.items)
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data=data)


@router.get("/suggest", response_model=Result[SuggestResponse])
async def suggest(
    session: Session,
    q: Annotated[str, Query(max_length=100)] = "",
    limit: Annotated[int, Query(ge=1, le=12)] = 8,
):
    data = await suggest_search(session, q=q, limit=limit)
    return Result(data=data)


@router.get("/hot", response_model=Result[HotSearchResponse])
async def hot(
    request: Request,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=20)] = 10,
):
    data = await hot_search(session, getattr(request.app.state, "redis", None), limit=limit)
    return Result(data=data)
