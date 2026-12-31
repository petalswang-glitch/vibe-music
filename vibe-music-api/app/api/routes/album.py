from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import get_cache
from app.db.session import get_session
from app.models import Album, Artist, Song, SongArtist
from app.repositories import catalogue as repository
from app.schemas.song import PageResult, Result, SongView
from app.services.auth import optional_user_id
from app.services.favorite import mark_songs

router = APIRouter(prefix="/v1", tags=["albums & credits"])
Session = Annotated[AsyncSession, Depends(get_session)]
EntityId = Annotated[int, Path(gt=0, le=2**63 - 1)]


@router.get("/albums")
async def list_albums(
    session: Session,
    page_num: Annotated[int, Query(alias="pageNum", ge=1)] = 1,
    page_size: Annotated[int, Query(alias="pageSize", ge=1, le=100)] = 20,
    keyword: Annotated[str | None, Query(max_length=100)] = None,
):
    statement = select(
        Album.id.label("album_id"),
        Album.title,
        Album.artist_id,
        Artist.name.label("artist_name"),
        Album.cover_url,
        Album.release_date,
    ).outerjoin(Artist, Album.artist_id == Artist.id)
    if keyword and keyword.strip():
        statement = statement.where(repository.contains(Album.title, keyword.strip()))
    total, rows = await repository.page(
        session, statement, page_num, page_size, (Album.release_date.desc().nulls_last(), Album.id)
    )
    items = [
        {
            "albumId": r["album_id"],
            "title": r["title"],
            "artistId": r["artist_id"],
            "artistName": r["artist_name"],
            "coverUrl": r["cover_url"],
            "releaseDate": r["release_date"].isoformat() if r["release_date"] else None,
        }
        for r in rows
    ]
    return Result(data=PageResult(total=total, items=items))


@router.get("/albums/{album_id}")
async def album_detail(
    album_id: EntityId, request: Request, response: Response, session: Session
):
    async def _load_album():
        row = (
            await session.execute(
                select(
                    Album.id.label("album_id"),
                    Album.title,
                    Album.artist_id,
                    Artist.name.label("artist_name"),
                    Album.cover_url,
                    Album.release_date,
                    Album.introduction,
                )
                .outerjoin(Artist, Album.artist_id == Artist.id)
                .where(Album.id == album_id)
            )
        ).mappings().first()
        if row is None:
            return None
        songs = await repository.mappings(
            session,
            repository.song_selection().where(Song.album_id == album_id).order_by(Song.id),
        )
        return {
            "albumId": row["album_id"],
            "title": row["title"],
            "artistId": row["artist_id"],
            "artistName": row["artist_name"],
            "coverUrl": row["cover_url"],
            "releaseDate": row["release_date"].isoformat() if row["release_date"] else None,
            "introduction": row["introduction"],
            "songs": [SongView(**s).model_dump(mode="json", by_alias=True) for s in songs],
        }

    cache = get_cache(request)
    data = (
        await cache.get_or_load(
            f"cache:album:v1:{album_id}", _load_album, l1_ttl=20.0, l2_ttl=600, jitter=120
        )
        if cache is not None
        else await _load_album()
    )
    if data is None:
        raise HTTPException(404, "专辑不存在")
    # Fresh per-user favorite decoration (动静分离)
    songs_copy = [dict(item) for item in data["songs"]]
    user_id = await optional_user_id(request, session)
    if user_id is not None and songs_copy:
        song_models = [SongView.model_validate(item) for item in songs_copy]
        await mark_songs(session, user_id, song_models)
        songs_copy = [m.model_dump(mode="json", by_alias=True) for m in song_models]
    response.headers["Cache-Control"] = "private, no-store"
    return Result(data={**data, "songs": songs_copy})


@router.get("/songs/{song_id}/credits")
async def song_credits(song_id: EntityId, session: Session):
    song = await session.get(Song, song_id)
    if song is None:
        raise HTTPException(404, "歌曲不存在")
    artists = (
        await session.execute(
            select(
                Artist.id.label("artist_id"),
                Artist.name.label("artist_name"),
                Artist.avatar,
                SongArtist.role,
                SongArtist.position,
            )
            .join(SongArtist, SongArtist.artist_id == Artist.id)
            .where(SongArtist.song_id == song_id)
            .order_by(SongArtist.position, Artist.id)
        )
    ).mappings().all()
    album = None
    if song.album_id is not None:
        album_row = await session.get(Album, song.album_id)
        if album_row is not None:
            album = {
                "albumId": album_row.id,
                "title": album_row.title,
                "coverUrl": album_row.cover_url,
                "releaseDate": (
                    album_row.release_date.isoformat() if album_row.release_date else None
                ),
            }
    return Result(
        data={
            "songId": song.id,
            "album": album,
            "artists": [
                {
                    "artistId": a["artist_id"],
                    "artistName": a["artist_name"],
                    "avatar": a["avatar"],
                    "role": a["role"],
                    "position": a["position"],
                }
                for a in artists
            ],
            "totalArtists": await session.scalar(
                select(func.count()).select_from(SongArtist).where(SongArtist.song_id == song_id)
            )
            or 0,
        }
    )
