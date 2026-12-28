from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.schemas.community import FeedbackInput, PlaylistComment, SongComment
from app.schemas.song import Result
from app.services import community as service
from app.services.auth import locked_user, optional_user_id

router = APIRouter(tags=["comments", "feedback"])
Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("/comment/addSongComment", response_model=Result[None])
async def add_song(query: SongComment, request: Request, session: Session):
    user = await locked_user(request, session)
    await service.add_comment(
        session, user.id, query.song_id, query.content, parent_id=query.parent_id
    )
    return Result(message="添加成功", data=None)


@router.post("/comment/addPlaylistComment", response_model=Result[None])
async def add_playlist(query: PlaylistComment, request: Request, session: Session):
    user = await locked_user(request, session)
    await service.add_comment(
        session,
        user.id,
        query.playlist_id,
        query.content,
        playlist=True,
        parent_id=query.parent_id,
    )
    return Result(message="添加成功", data=None)


@router.get("/v1/comments")
async def list_comments(
    request: Request,
    session: Session,
    target_type: Annotated[Literal["song", "playlist"], Query(alias="targetType")],
    target_id: Annotated[int, Query(alias="targetId", gt=0, le=2**63 - 1)],
    cursor: Annotated[int | None, Query(gt=0, le=2**63 - 1)] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    user_id = await optional_user_id(request, session)
    data = await service.list_comments_cursor(
        session,
        target_type=target_type,
        target_id=target_id,
        cursor=cursor,
        limit=limit,
        user_id=user_id,
    )
    return Result(data=data)


@router.patch("/comment/likeComment/{id}", response_model=Result[None])
async def like(id: int, request: Request, session: Session):
    user = await locked_user(request, session)
    await service.count_like(session, user.id, id, 1)
    return Result(message="成功", data=None)


@router.patch("/comment/cancelLikeComment/{id}", response_model=Result[None])
async def cancel_like(id: int, request: Request, session: Session):
    user = await locked_user(request, session)
    await service.count_like(session, user.id, id, -1)
    return Result(message="成功", data=None)


@router.delete("/comment/deleteComment/{id}", response_model=Result[None])
async def delete_comment(id: int, request: Request, session: Session):
    user = await locked_user(request, session)
    await service.delete_comment(session, user.id, id)
    return Result(message="删除成功", data=None)


@router.post("/feedback/addFeedback", response_model=Result[None])
async def add_feedback(body: FeedbackInput, request: Request, session: Session):
    user = await locked_user(request, session)
    await service.add_feedback(session, user.id, body.content)
    return Result(message="添加成功", data=None)
