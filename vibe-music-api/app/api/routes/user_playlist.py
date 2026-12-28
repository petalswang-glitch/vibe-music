from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.schemas.song import Result
from app.schemas.user_playlist import (
    PlaylistTrackAdd,
    PlaylistTrackOrder,
    UserPlaylistCreate,
    UserPlaylistSummary,
    UserPlaylistUpdate,
)
from app.services import user_playlist as service
from app.services.auth import locked_user

router = APIRouter(prefix="/v1/playlists", tags=["user playlists"])
Session = Annotated[AsyncSession, Depends(get_session)]
PlaylistId = Annotated[int, Path(gt=0, le=2**63 - 1)]
SongId = Annotated[int, Path(gt=0, le=2**63 - 1)]


@router.get("/mine", response_model=Result[list[UserPlaylistSummary]])
async def mine(request: Request, session: Session):
    user = await locked_user(request, session)
    rows = await service.list_owned(session, user.id)
    return Result(data=[UserPlaylistSummary(**row) for row in rows])


@router.post("", response_model=Result[UserPlaylistSummary])
async def create(body: UserPlaylistCreate, request: Request, session: Session):
    user = await locked_user(request, session)
    row = await service.create(session, user.id, body)
    return Result(
        message="创建成功",
        data=UserPlaylistSummary(
            playlist_id=row.id,
            title=row.title,
            cover_url=row.cover_url,
            introduction=row.introduction,
            style=row.style,
            visibility=row.visibility,
            is_official=row.is_official,
            song_count=0,
        ),
    )


@router.patch("/{playlist_id}", response_model=Result[None])
async def update(
    playlist_id: PlaylistId, body: UserPlaylistUpdate, request: Request, session: Session
):
    user = await locked_user(request, session)
    await service.update(session, user.id, playlist_id, body)
    return Result(message="更新成功", data=None)


@router.delete("/{playlist_id}", response_model=Result[None])
async def remove(playlist_id: PlaylistId, request: Request, session: Session):
    user = await locked_user(request, session)
    await service.remove(session, user.id, playlist_id)
    return Result(message="删除成功", data=None)


@router.post("/{playlist_id}/tracks", response_model=Result[None])
async def add_track(
    playlist_id: PlaylistId, body: PlaylistTrackAdd, request: Request, session: Session
):
    user = await locked_user(request, session)
    await service.add_track(session, user.id, playlist_id, body.song_id)
    return Result(message="已添加到歌单", data=None)


@router.delete("/{playlist_id}/tracks/{song_id}", response_model=Result[None])
async def remove_track(
    playlist_id: PlaylistId, song_id: SongId, request: Request, session: Session
):
    user = await locked_user(request, session)
    await service.remove_track(session, user.id, playlist_id, song_id)
    return Result(message="已从歌单移除", data=None)


@router.patch("/{playlist_id}/tracks/order", response_model=Result[None])
async def reorder_tracks(
    playlist_id: PlaylistId, body: PlaylistTrackOrder, request: Request, session: Session
):
    user = await locked_user(request, session)
    await service.reorder_tracks(session, user.id, playlist_id, body.song_ids)
    return Result(message="排序已保存", data=None)
