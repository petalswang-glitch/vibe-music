import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Path, Query, Request, Response, UploadFile
from minio.error import S3Error
from pydantic import Field
from sqlalchemy import func, select
from starlette.concurrency import run_in_threadpool

from app.api.routes.admin import Administrator, Session
from app.core.cache import get_cache
from app.models import Song
from app.repositories.catalogue import contains
from app.schemas.admin import LegacyId
from app.schemas.admin_metadata import ApplyCoverUrl, MetadataSearchResult
from app.schemas.admin_song import ManagedSong, SongAdd, SongSearch, SongUpdate
from app.schemas.song import ApiModel, PageResult, Result
from app.services import admin_song as service
from app.services.admin_media import cleanup
from app.services.audit import log_admin_action
from app.services.metadata import search_metadata


class PresignAudioInput(ApiModel):
    filename: str = Field(min_length=1, max_length=255)


class ConfirmAudioInput(ApiModel):
    object_key: str = Field(min_length=5, max_length=1024)
    duration: str = Field(min_length=1, max_length=10, pattern=r"^\d+(?:\.\d+)?$")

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
    await log_admin_action(
        session, admin_id=admin.id, action="song.add", target_type="song", detail=body.song_name
    )
    return Result(message="添加成功", data=None)


async def _invalidate_songs(request: Request, song_ids: list[int]) -> None:
    cache = get_cache(request)
    if cache is None:
        return
    for sid in song_ids:
        await cache.invalidate(f"cache:song:meta:v1:{sid}")


@router.put("/updateSong", response_model=Result[None])
async def edit(body: SongUpdate, admin: Administrator, session: Session, request: Request):
    await service.edit(session, body)
    await _invalidate_songs(request, [body.song_id])
    await log_admin_action(
        session,
        admin_id=admin.id,
        action="song.update",
        target_type="song",
        target_id=body.song_id,
    )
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
    await log_admin_action(
        session, admin_id=admin.id, action="song.apply_cover_url", target_type="song", target_id=id
    )
    return Result(message="更新成功", data=None)


@router.post("/songs/{id}/presignAudio")
async def presign_audio(
    id: Id, body: PresignAudioInput, admin: Administrator, session: Session, request: Request
):
    song = await session.get(Song, id)
    if song is None:
        raise HTTPException(404, "歌曲不存在")
    ext = body.filename.rsplit(".", 1)[-1].lower() if "." in body.filename else ""
    if ext not in {"mp3", "flac", "wav", "ogg", "m4a", "aac"}:
        raise HTTPException(422, "仅支持 mp3/flac/wav/ogg/m4a/aac 音频格式")
    key = f"songs/{id}/{uuid.uuid4().hex}.{ext}"
    settings = request.app.state.settings
    url = await run_in_threadpool(
        request.app.state.media_store.presigned_put_object,
        settings.minio_bucket,
        key,
        expires=timedelta(seconds=settings.media_url_ttl_seconds),
    )
    return Result(
        data={"objectKey": key, "uploadUrl": url, "expiresIn": settings.media_url_ttl_seconds}
    )


@router.post("/songs/{id}/confirmAudio", response_model=Result[None])
async def confirm_audio(
    id: Id, body: ConfirmAudioInput, admin: Administrator, session: Session, request: Request
):
    prefix = f"songs/{id}/"
    if not body.object_key.startswith(prefix) or ".." in body.object_key:
        raise HTTPException(400, "音频对象路径无效")
    if float(body.duration) <= 0:
        raise HTTPException(422, "音频时长无效")
    settings = request.app.state.settings
    try:
        await run_in_threadpool(
            request.app.state.media_store.stat_object, settings.minio_bucket, body.object_key
        )
    except S3Error:
        raise HTTPException(404, "尚未在对象存储找到上传完成的音频文件") from None
    row = await service.locked_song(session, id)
    old_key = row.audio_key
    row.audio_key = body.object_key
    row.audio_url = f"/media/{body.object_key}"
    row.duration = body.duration
    row.duration_ms = round(float(body.duration) * 1000)
    await session.commit()
    if old_key and old_key != body.object_key:
        await cleanup(session, request, [old_key])
    await log_admin_action(
        session,
        admin_id=admin.id,
        action="song.confirm_audio",
        target_type="song",
        target_id=id,
        detail=body.object_key,
    )
    return Result(message="更新成功", data=None)


@router.patch("/updateSongCover/{id}", response_model=Result[None])
async def cover(
    id: Id, cover: UploadFile, admin: Administrator, session: Session, request: Request
):
    await service.cover(session, request, id, cover)
    await _invalidate_songs(request, [id])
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
    await _invalidate_songs(request, [id])
    return Result(message="更新成功", data=None)


@router.delete("/deleteSong/{id}", response_model=Result[None])
async def remove(id: Id, admin: Administrator, session: Session, request: Request):
    await service.remove(session, request, [id], single=True)
    await _invalidate_songs(request, [id])
    await log_admin_action(
        session, admin_id=admin.id, action="song.delete", target_type="song", target_id=id
    )
    return Result(message="删除成功", data=None)


@router.delete("/deleteSongs", response_model=Result[None])
async def remove_many(
    ids: list[LegacyId], admin: Administrator, session: Session, request: Request
):
    await service.remove(session, request, ids)
    await _invalidate_songs(request, list(ids))
    await log_admin_action(
        session,
        admin_id=admin.id,
        action="song.delete_batch",
        target_type="song",
        detail=",".join(str(i) for i in ids[:50]),
    )
    return Result(message="删除成功", data=None)
