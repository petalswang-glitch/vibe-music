"""Play-event-backed music charts (7d / 30d)."""

from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Artist, PlayEvent, Song
from app.repositories import catalogue as repository
from app.services.redis_features import top_song_ids_from_zset

WINDOW_DAYS = {"7d": 7, "30d": 30}


async def top_songs(
    session: AsyncSession,
    *,
    window: str = "7d",
    limit: int = 20,
    redis: Redis | None = None,
) -> list[dict]:
    days = WINDOW_DAYS.get(window, 7)
    capped_limit = min(max(limit, 1), 100)

    # Prefer real-time Redis ZSet charts when populated; fallback to PostgreSQL PlayEvent.
    zset_pairs = await top_song_ids_from_zset(redis, days=days, limit=capped_limit)
    if zset_pairs:
        score_map = dict(zset_pairs)
        rows = await repository.mappings(
            session,
            repository.song_selection().where(Song.id.in_(list(score_map.keys()))),
        )
        by_id = {r["song_id"]: r for r in rows}
        ordered = [
            {**by_id[sid], "play_count": score_map[sid], "rank": rank}
            for rank, (sid, _) in enumerate(
                [(s, c) for s, c in zset_pairs if s in by_id], start=1
            )
        ]
        if ordered:
            return ordered

    cutoff = datetime.now(UTC) - timedelta(days=days)
    counts = (
        select(PlayEvent.song_id, func.count().label("play_count"))
        .where(PlayEvent.created_at >= cutoff, PlayEvent.source != "skip")
        .group_by(PlayEvent.song_id)
        .order_by(func.count().desc(), PlayEvent.song_id.desc())
        .limit(capped_limit)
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
