"""User-created playlists with ownership checks, visibility, and explicit track ordering."""

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from app.core.security import BusinessError
from app.models import Playlist, PlaylistBinding, Song

MAX_PLAYLISTS_PER_USER = 50


async def list_owned(session, user_id: int) -> list[dict]:
    counts = (
        select(PlaylistBinding.playlist_id, func.count().label("cnt"))
        .group_by(PlaylistBinding.playlist_id)
        .subquery()
    )
    rows = await session.execute(
        select(
            Playlist.id.label("playlist_id"),
            Playlist.title,
            Playlist.cover_url,
            Playlist.introduction,
            Playlist.style,
            Playlist.visibility,
            Playlist.is_official,
            func.coalesce(counts.c.cnt, 0).label("song_count"),
        )
        .outerjoin(counts, counts.c.playlist_id == Playlist.id)
        .where(Playlist.owner_id == user_id)
        .order_by(Playlist.update_time.desc(), Playlist.id.desc())
    )
    return [dict(row) for row in rows.mappings()]


async def _owned_playlist(session, user_id: int, playlist_id: int) -> Playlist:
    row = await session.scalar(
        select(Playlist).where(Playlist.id == playlist_id).with_for_update()
    )
    if row is None:
        raise HTTPException(404, "歌单不存在")
    if row.owner_id != user_id:
        raise HTTPException(403, "您没有权限修改此歌单")
    return row


async def create(session, user_id: int, body) -> Playlist:
    current = await session.scalar(
        select(func.count()).select_from(Playlist).where(Playlist.owner_id == user_id)
    )
    if (current or 0) >= MAX_PLAYLISTS_PER_USER:
        raise BusinessError(f"每个用户最多创建 {MAX_PLAYLISTS_PER_USER} 个歌单")
    now = datetime.now(UTC)
    row = Playlist(
        title=body.title.strip(),
        introduction=body.introduction.strip() if body.introduction else None,
        style=body.style.strip() if body.style else None,
        visibility=body.visibility,
        owner_id=user_id,
        is_official=False,
        create_time=now,
        update_time=now,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


async def update(session, user_id: int, playlist_id: int, body) -> Playlist:
    row = await _owned_playlist(session, user_id, playlist_id)
    if body.title is not None:
        row.title = body.title.strip()
    if "introduction" in body.model_fields_set:
        row.introduction = body.introduction.strip() if body.introduction else None
    if "style" in body.model_fields_set:
        row.style = body.style.strip() if body.style else None
    if body.visibility is not None:
        row.visibility = body.visibility
    row.update_time = datetime.now(UTC)
    await session.commit()
    return row


async def remove(session, user_id: int, playlist_id: int) -> None:
    row = await _owned_playlist(session, user_id, playlist_id)
    await session.delete(row)
    await session.commit()


async def add_track(session, user_id: int, playlist_id: int, song_id: int) -> None:
    row = await _owned_playlist(session, user_id, playlist_id)
    song = await session.get(Song, song_id)
    if song is None:
        raise HTTPException(404, "歌曲不存在")
    exists = await session.scalar(
        select(PlaylistBinding.song_id).where(
            PlaylistBinding.playlist_id == playlist_id, PlaylistBinding.song_id == song_id
        )
    )
    if exists is not None:
        raise BusinessError("歌曲已在歌单中")
    max_pos = await session.scalar(
        select(func.max(PlaylistBinding.position)).where(
            PlaylistBinding.playlist_id == playlist_id
        )
    )
    session.add(
        PlaylistBinding(playlist_id=playlist_id, song_id=song_id, position=(max_pos or 0) + 1)
    )
    row.update_time = datetime.now(UTC)
    if not row.cover_url and song.cover_url:
        row.cover_url, row.cover_key = song.cover_url, song.cover_key
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise BusinessError("歌曲已在歌单中") from None


async def remove_track(session, user_id: int, playlist_id: int, song_id: int) -> None:
    row = await _owned_playlist(session, user_id, playlist_id)
    res = await session.execute(
        delete(PlaylistBinding).where(
            PlaylistBinding.playlist_id == playlist_id, PlaylistBinding.song_id == song_id
        )
    )
    if not res.rowcount:
        raise HTTPException(404, "歌单中未找到该歌曲")
    row.update_time = datetime.now(UTC)
    await session.commit()


async def reorder_tracks(session, user_id: int, playlist_id: int, song_ids: list[int]) -> None:
    row = await _owned_playlist(session, user_id, playlist_id)
    if len(song_ids) != len(set(song_ids)):
        raise HTTPException(422, "排序列表中存在重复歌曲")
    bindings = {
        b.song_id: b
        for b in (
            await session.scalars(
                select(PlaylistBinding).where(PlaylistBinding.playlist_id == playlist_id)
            )
        ).all()
    }
    if set(song_ids) != set(bindings.keys()):
        raise HTTPException(422, "排序列表必须完整包含当前歌单的所有歌曲")
    for pos, song_id in enumerate(song_ids, start=1):
        bindings[song_id].position = pos
    row.update_time = datetime.now(UTC)
    await session.commit()
