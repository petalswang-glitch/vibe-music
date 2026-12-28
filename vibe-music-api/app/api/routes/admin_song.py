from typing import Annotated

from fastapi import APIRouter, Form, Path, Query, Request, Response, UploadFile
from sqlalchemy import func, select

from app.api.routes.admin import Administrator, Session
from app.models import Song
from app.repositories.catalogue import contains
from app.schemas.admin import LegacyId
from app.schemas.admin_metadata import ApplyCoverUrl, MetadataSearchResult
from app.schemas.admin_song import ManagedSong, SongAdd, SongSearch, SongUpdate
from app.schemas.song import PageResult, Result
from app.services import admin_song as service
from app.services.metadata import search_metadata

router = APIRouter(prefix="/admin", tags=["song management"])
Id = Annotated[int, Path(ge=-(2**63), le=2**63 - 1)]


@router.get("/getAllSongsCount", response_model=Result[int])
async def count(
    admin: Administrator, session: Session, response: Response, style: str | None = None
):
    statement = select(func.count()).select_from(Song)
    if style is not None:
        statement = statement.where(contains(Song.style, style))
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data=await session.scalar(statement))


@router.post("/getAllSongsByArtist", response_model=Result[PageResult[ManagedSong]])
async def listing(body: SongSearch, admin: Administrator, session: Session, response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    return await service.listing(session, body)


@router.post("/addSong", response_model=Result[None])
async def add(body: SongAdd, admin: Administrator, session: Session):
    await service.add(session, body)
    return Result(message="添加成功", data=None)


@router.put("/updateSong", response_model=Result[None])
async def edit(body: SongUpdate, admin: Administrator, session: Session):
    await service.edit(session, body)
    return Result(message="更新成功", data=None)


@router.get("/metadata/search", response_model=Result[MetadataSearchResult])
async def metadata_search(
    admin: Administrator,
    request: Request,
    response: Response,
    title: Annotated[str, Query(min_length=1, max_length=255)],
    artist: Annotated[str | None, Query(max_length=100)] = None,
    album: Annotated[str | None, Query(max_length=255)] = None,
    duration: Annotated[float | None, Query(gt=0, le=36000)] = None,
):
    client = getattr(request.app.state, "metadata_http", request.app.state.media_http)
    data = await search_metadata(
        client,
        request.app.state.redis,
        title=title,
        artist=artist,
        album=album,
        duration=duration,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data=MetadataSearchResult(**data))


@router.post("/songs/{id}/applyCoverUrl", response_model=Result[None])
async def apply_cover_url(
    id: Id, body: ApplyCoverUrl, admin: Administrator, session: Session, request: Request
):
    await service.cover_from_url(session, request, id, body.cover_url)
    return Result(message="更新成功", data=None)


@router.patch("/updateSongCover/{id}", response_model=Result[None])
async def cover(
    id: Id, cover: UploadFile, admin: Administrator, session: Session, request: Request
):
    await service.cover(session, request, id, cover)
    return Result(message="更新成功", data=None)


@router.patch("/updateSongAudio/{id}", response_model=Result[None])
async def audio(
    id: Id,
    audio: UploadFile,
    duration: Annotated[str, Form(min_length=1, max_length=10, pattern=r"^\d+(?:\.\d+)?$")],
    admin: Administrator,
    session: Session,
    request: Request,
):
    if float(duration) <= 0:
        from app.core.security import BusinessError

        raise BusinessError("音频时长无效")
    await service.audio(session, request, id, audio, duration)
    return Result(message="更新成功", data=None)


@router.delete("/deleteSong/{id}", response_model=Result[None])
async def remove(id: Id, admin: Administrator, session: Session, request: Request):
    await service.remove(session, request, [id], single=True)
    return Result(message="删除成功", data=None)


@router.delete("/deleteSongs", response_model=Result[None])
async def remove_many(
    ids: list[LegacyId], admin: Administrator, session: Session, request: Request
):
    await service.remove(session, request, ids)
    return Result(message="删除成功", data=None)
