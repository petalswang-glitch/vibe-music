from datetime import timedelta
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from app.api.routes.media import read_media
from app.core.cache import get_cache
from app.db.session import get_session
from app.models import Song
from app.schemas.song import ApiModel, PageResult, Result, SongQuery, SongView
from app.services.auth import locked_user, optional_user_id
from app.services.charts import top_songs
from app.services.favorite import mark_songs
from app.services.listening import (
    clear_history,
    delete_history_song,
    dislike_song,
    list_history,
    record_listening,
    record_skip,
    undislike_song,
)
from app.services.media_signing import signed_media_url
from app.services.redis_features import record_chart_play
from app.services.song import get_all_songs


class SkipPayload(ApiModel):
    played_ms: int = Field(default=0, ge=0, le=30_000)


class DislikePayload(ApiModel):
    song_id: int = Field(gt=0, le=2**63 - 1)
    reason: str | None = Field(default=None, max_length=64)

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
    async def _load_charts():
        rows = await top_songs(
            session,
            window=window,
            limit=limit,
            redis=getattr(request.app.state, "redis", None),
        )
        return [
            {
                **SongView(**row).model_dump(mode="json", by_alias=True),
                "playCount": row["play_count"],
                "rank": row["rank"],
            }
            for row in rows
        ]

    cache = get_cache(request)
    cached_items = (
        await cache.get_or_load_logical(
            f"cache:charts:v1:{window}:{limit}",
            _load_charts,
            l1_ttl=15.0,
            logical_ttl=120,
            hard_ttl=3600,
        )
        if cache is not None
        else await _load_charts()
    )
    items = [dict(item) for item in cached_items]
    user_id = await optional_user_id(request, session)
    if user_id is not None and items:
        song_models = [SongView.model_validate(item) for item in items]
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
    await record_chart_play(getattr(request.app.state, "redis", None), song_id)
    cache = get_cache(request)
    if cache is not None:
        await cache.invalidate("cache:charts:v1:7d:20", delay_ms=0)
        await cache.invalidate("cache:charts:v1:30d:20", delay_ms=0)
    return Result(data=None)


@router.post("/song/{song_id}/skip", response_model=Result[dict[str, bool]])
async def skip_song(
    song_id: SongId,
    request: Request,
    session: Session,
    body: SkipPayload | None = None,
):
    user = await locked_user(request, session)
    recorded = await record_skip(
        session, user.id, song_id, played_ms=body.played_ms if body else 0
    )
    return Result(data={"recorded": recorded})


@router.post("/v1/recommend/dislike", response_model=Result[dict[str, int | bool]])
async def recommend_dislike(body: DislikePayload, request: Request, session: Session):
    user = await locked_user(request, session)
    await dislike_song(session, user.id, body.song_id, reason=body.reason)
    return Result(message="已减少此类推荐", data={"songId": body.song_id, "disliked": True})


@router.delete("/v1/recommend/dislike/{song_id}", response_model=Result[dict[str, int | bool]])
async def recommend_undislike(song_id: SongId, request: Request, session: Session):
    user = await locked_user(request, session)
    removed = await undislike_song(session, user.id, song_id)
    return Result(message="已撤销不感兴趣", data={"songId": song_id, "removed": removed})


@router.get("/v1/listening/history")
async def listening_history(
    request: Request,
    response: Response,
    session: Session,
    page_num: Annotated[int, Query(alias="pageNum", ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
):
    user = await locked_user(request, session)
    total, rows = await list_history(session, user.id, page_num=page_num, page_size=page_size)
    song_models = [SongView(**row) for row in rows]
    await mark_songs(session, user.id, song_models)
    items = [
        {
            **model.model_dump(mode="json", by_alias=True),
            "playCount": int(rows[idx]["play_count"]),
            "lastPlayedAt": rows[idx]["last_played_at"].isoformat(),
        }
        for idx, model in enumerate(song_models)
    ]
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data={"total": total, "items": items})


@router.delete("/v1/listening/history/{song_id}", response_model=Result[None])
async def remove_history_item(song_id: SongId, request: Request, session: Session):
    user = await locked_user(request, session)
    await delete_history_song(session, user.id, song_id)
    return Result(message="已从播放历史移除", data=None)


@router.delete("/v1/listening/history", response_model=Result[dict[str, int]])
async def clear_user_history(request: Request, session: Session):
    user = await locked_user(request, session)
    deleted = await clear_history(session, user.id)
    return Result(message="已清空播放历史", data={"deleted": deleted})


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
