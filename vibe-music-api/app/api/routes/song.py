from datetime import timedelta
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.api.routes.media import read_media
from app.db.session import get_session
from app.models import Song
from app.schemas.song import PageResult, Result, SongQuery, SongView
from app.services.auth import locked_user, optional_user_id
from app.services.charts import top_songs
from app.services.favorite import mark_songs
from app.services.listening import record_listening
from app.services.media_signing import signed_media_url
from app.services.song import get_all_songs

router = APIRouter(tags=["songs"])
Session = Annotated[AsyncSession, Depends(get_session)]
SongId = Annotated[int, Path(gt=0, le=2**63 - 1)]


@router.get("/v1/songs/charts")
async def charts(
    request: Request,
    response: Response,
    session: Session,
    window: Annotated[Literal["7d", "30d"], Query()] = "7d",
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    rows = await top_songs(session, window=window, limit=limit)
    items = [
        {
            **SongView(**row).model_dump(mode="json", by_alias=True),
            "playCount": row["play_count"],
            "rank": row["rank"],
        }
        for row in rows
    ]
    user_id = await optional_user_id(request, session)
    if user_id is not None and items:
        song_models = [SongView(**row) for row in rows]
        await mark_songs(session, user_id, song_models)
        for idx, model in enumerate(song_models):
            items[idx]["likeStatus"] = model.like_status
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data={"window": window, "items": items})


@router.get("/song/{song_id}/stream-url")
async def stream_url(song_id: SongId, request: Request, response: Response, session: Session):
    song = await session.get(Song, song_id)
    if song is None or not song.audio_key:
        raise HTTPException(404, "音频资源不可用")
    settings = request.app.state.settings
    url = (
        signed_media_url(song.audio_key, settings, request.app.state.auth_secret)
        if settings.media_signed_audio_enabled
        else f"/media/{song.audio_key}"
    )
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data={"url": url, "expiresIn": settings.media_url_ttl_seconds})


@router.get("/song/{song_id}/download-url")
async def download_url(song_id: SongId, request: Request, response: Response, session: Session):
    await locked_user(request, session)
    song = await session.get(Song, song_id)
    if song is None or not song.audio_key:
        raise HTTPException(404, "音频资源不可用")
    key, name = song.audio_key, song.name
    await session.commit()
    settings = request.app.state.settings
    extension = key.rsplit(".", 1)[-1].lower()
    if extension not in {"mp3", "flac", "wav", "ogg", "m4a", "aac"}:
        extension = "mp3"
    filename = f"{name}.{extension}"
    disposition = f"attachment; filename*=UTF-8''{quote(filename, safe='')}"
    url = await run_in_threadpool(
        request.app.state.media_store.presigned_get_object,
        settings.minio_bucket,
        key,
        expires=timedelta(seconds=settings.media_url_ttl_seconds),
        response_headers={"response-content-disposition": disposition},
    )
    response.headers["Cache-Control"] = "private, no-store"
    return Result(
        data={"url": url, "expiresIn": settings.media_url_ttl_seconds, "filename": filename}
    )


@router.post("/song/{song_id}/listen", response_model=Result[None])
async def listen(song_id: SongId, request: Request, session: Session):
    user = await locked_user(request, session)
    await record_listening(session, user.id, song_id)
    return Result(data=None)


@router.get("/song/{song_id}/download")
async def download(song_id: SongId, request: Request, session: Session):
    await locked_user(request, session)
    song = await session.get(Song, song_id)
    if song is None or not song.audio_key:
        raise HTTPException(404, "音频资源不可用")
    key, name = song.audio_key, song.name
    # Release the user's row lock before a potentially long audio transfer.
    await session.commit()
    response = await read_media(key, request)
    extension = key.rsplit(".", 1)[-1].lower()
    if extension not in {"mp3", "flac", "wav", "ogg", "m4a", "aac"}:
        extension = "mp3"
    response.headers["Content-Disposition"] = (
        f"attachment; filename*=UTF-8''{quote(name, safe='')}.{extension}"
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@router.post("/song/getAllSongs", response_model=Result[PageResult[SongView]])
async def songs(
    query: SongQuery,
    request: Request,
    response: Response,
    session: Annotated[AsyncSession, Depends(get_session)],
):
    user_id = await optional_user_id(request, session)
    result = await get_all_songs(session, query)
    await mark_songs(session, user_id, result.data.items)
    response.headers["Cache-Control"] = "private, no-store"
    return result
