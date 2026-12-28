"""Play-event-backed music charts (7d / 30d)."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Artist, PlayEvent, Song
from app.repositories import catalogue as repository

WINDOW_DAYS = {"7d": 7, "30d": 30}


async def top_songs(
    session: AsyncSession, *, window: str = "7d", limit: int = 20
) -> list[dict]:
    days = WINDOW_DAYS.get(window, 7)
    cutoff = datetime.now(UTC) - timedelta(days=days)
    counts = (
        select(PlayEvent.song_id, func.count().label("play_count"))
        .where(PlayEvent.created_at >= cutoff)
        .group_by(PlayEvent.song_id)
        .order_by(func.count().desc(), PlayEvent.song_id.desc())
        .limit(min(max(limit, 1), 100))
        .subquery()
    )
    rows = await repository.mappings(
        session,
        select(
            Song.id.label("song_id"),
            Song.name.label("song_name"),
            Artist.name.label("artist_name"),
            Song.album,
            Song.duration,
            Song.cover_url,
            Song.audio_url,
            Song.release_time,
            counts.c.play_count,
        )
        .join(counts, counts.c.song_id == Song.id)
        .outerjoin(Artist, Song.artist_id == Artist.id)
        .order_by(counts.c.play_count.desc(), Song.id.desc()),
    )
    return [{**row, "rank": idx + 1} for idx, row in enumerate(rows)]
