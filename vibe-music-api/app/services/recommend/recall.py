"""Layer 2: Multi-path recall, Redis pool cache, exposure dedup, and orchestration."""

import json
import logging
import time
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Favorite,
    Genre,
    PlayEvent,
    Playlist,
    Song,
    SongArtist,
    SongSimilarity,
    Style,
)
from app.repositories import catalogue as repository
from app.services.recommend.profile import UserProfile, build_user_profile
from app.services.recommend.ranker import diversify_and_select, score_candidates

logger = logging.getLogger(__name__)

POOL_TTL = 30 * 60
POOL_SIZE = 80
STYLE_RECALL_CAP = 45
ITEMCF_RECALL_CAP = 25
HOT_WINDOW_DAYS = 30
HOT_RECALL_LIMIT = 40
FRESH_RECALL_LIMIT = 40
EXPOSED_TTL = 6 * 3600
EXPOSED_LIMIT = 200
_INTERNAL_KEYS = ("artist_id", "has_audio")


def pool_key(user_id: int, fingerprint: str) -> str:
    return f"recommend:songs:v2:{user_id}:{fingerprint}"


def _exposed_key(user_id: int) -> str:
    return f"recommend:exposed:v1:{user_id}"


def _valid_id_list(value: object, *, max_len: int) -> list[int] | None:
    if (
        isinstance(value, list)
        and 0 < len(value) <= max_len
        and all(type(item) is int and 0 < item <= 2**63 - 1 for item in value)
        and len(set(value)) == len(value)
    ):
        return value
    return None


async def get_exposed_ids(
    redis: Redis | None,
    user_id: int,
    *,
    now_ts: float | None = None,
) -> set[int]:
    if redis is None:
        return set()
    cutoff = (now_ts if now_ts is not None else time.time()) - EXPOSED_TTL
    try:
        raw_ids = await redis.zrangebyscore(_exposed_key(user_id), cutoff, "+inf")
    except RedisError:
        logger.warning("Recommendation exposure read failed; continuing without dedup")
        return set()
    exposed: set[int] = set()
    for item in raw_ids or ():
        try:
            sid = int(item)
            if sid > 0:
                exposed.add(sid)
        except (ValueError, TypeError):
            continue
    return exposed


async def record_exposed_ids(
    redis: Redis | None,
    user_id: int,
    song_ids: list[int],
    *,
    now_ts: float | None = None,
) -> None:
    if redis is None or not song_ids:
        return
    ts = now_ts if now_ts is not None else time.time()
    key = _exposed_key(user_id)
    try:
        await redis.zremrangebyscore(key, "-inf", ts - EXPOSED_TTL)
        await redis.zadd(key, {str(sid): ts for sid in song_ids})
        await redis.zremrangebyrank(key, 0, -(EXPOSED_LIMIT + 1))
        await redis.expire(key, EXPOSED_TTL)
    except RedisError:
        logger.warning("Recommendation exposure write failed; ignoring")


async def recall_itemcf_scores(
    session: AsyncSession,
    profile: UserProfile,
    *,
    limit: int = 40,
) -> dict[int, float]:
    """ItemCF collaborative recall weighted by time-decayed seed song scores."""
    seed_ids = profile.top_seed_song_ids(limit=12)
    if not seed_ids:
        return {}
    stmt = select(
        SongSimilarity.song_id,
        SongSimilarity.similar_song_id,
        SongSimilarity.score,
    ).where(SongSimilarity.song_id.in_(seed_ids))
    if profile.excluded_song_ids:
        stmt = stmt.where(SongSimilarity.similar_song_id.not_in(profile.excluded_song_ids))

    aggregated: dict[int, float] = {}
    for seed_id, candidate_id, sim_score in (await session.execute(stmt)).all():
        weight = profile.song_scores.get(seed_id, 1.0)
        aggregated[candidate_id] = aggregated.get(candidate_id, 0.0) + weight * float(sim_score)

    ranked = sorted(aggregated.items(), key=lambda kv: (-kv[1], kv[0]))[:limit]
    return {song_id: round(score, 6) for song_id, score in ranked}


async def recall_personal_candidate_ids(
    session: AsyncSession,
    profile: UserProfile,
    *,
    limit: int = POOL_SIZE,
) -> list[int]:
    """Multi-path recall: top genres + ItemCF neighbors + top artists (excluding favs/dislikes)."""
    exclude = profile.excluded_song_ids
    order = (Song.release_time.desc().nulls_last(), Song.id.desc())

    style_ids: list[int] = []
    if profile.style_weights:
        top_styles = profile.top_style_ids()
        stmt = select(Song.id).where(
            Song.id.in_(select(Genre.song_id).where(Genre.style_id.in_(top_styles)))
        )
        if exclude:
            stmt = stmt.where(Song.id.not_in(exclude))
        style_ids = list(await session.scalars(stmt.order_by(*order).limit(limit)))

    cf_ids = list((await recall_itemcf_scores(session, profile, limit=limit)).keys())

    artist_ids: list[int] = []
    if profile.artist_weights:
        top_artists = profile.top_artist_ids()
        stmt = select(Song.id).where(
            or_(
                Song.artist_id.in_(top_artists),
                Song.id.in_(
                    select(SongArtist.song_id).where(SongArtist.artist_id.in_(top_artists))
                ),
            )
        )
        if exclude:
            stmt = stmt.where(Song.id.not_in(exclude))
        artist_ids = list(await session.scalars(stmt.order_by(*order).limit(limit)))

    merged: list[int] = []
    seen: set[int] = set()

    def take(source: list[int], quota: int):
        added = 0
        for sid in source:
            if len(merged) >= limit or added >= quota:
                break
            if sid not in seen:
                merged.append(sid)
                seen.add(sid)
                added += 1

    take(style_ids, STYLE_RECALL_CAP if (cf_ids or artist_ids) else limit)
    take(cf_ids, ITEMCF_RECALL_CAP)
    take(artist_ids, limit - len(merged))
    take(style_ids, limit - len(merged))
    take(cf_ids, limit - len(merged))
    return merged


async def cached_personal_pool(
    session: AsyncSession,
    redis: Redis | None,
    profile: UserProfile,
) -> list[int]:
    key = pool_key(profile.user_id, profile.fingerprint())
    cached_ids: list[int] | None = None
    if redis is not None:
        try:
            raw = await redis.get(key)
            if raw is not None:
                cached_ids = _valid_id_list(json.loads(raw), max_len=POOL_SIZE)
        except (RedisError, ValueError, TypeError, UnicodeDecodeError):
            logger.warning("Recommendation cache unavailable or malformed; rebuilding")

    if cached_ids is not None:
        existing = set(
            await session.scalars(select(Song.id).where(Song.id.in_(cached_ids)))
        )
        if len(existing) == len(cached_ids) and not (existing & profile.excluded_song_ids):
            return cached_ids

    ids = await recall_personal_candidate_ids(session, profile)
    if redis is not None and ids:
        try:
            await redis.set(key, json.dumps(ids), ex=POOL_TTL)
        except RedisError:
            logger.warning("Recommendation cache write failed; continuing")
    return ids


async def recall_hot_and_fresh(
    session: AsyncSession,
    *,
    exclude_ids: set[int],
    now: datetime,
) -> tuple[list[int], dict[int, int]]:
    """Cold-start & exploration pool: 30-day real plays + newest catalogue tracks."""
    cutoff = now - timedelta(days=HOT_WINDOW_DAYS)
    hot_rows = (
        await session.execute(
            select(PlayEvent.song_id, func.count(PlayEvent.id).label("cnt"))
            .where(PlayEvent.created_at >= cutoff, PlayEvent.source != "skip")
            .group_by(PlayEvent.song_id)
            .order_by(func.count(PlayEvent.id).desc(), PlayEvent.song_id.desc())
            .limit(HOT_RECALL_LIMIT * 2)
        )
    ).all()
    hot_counts = {sid: int(cnt) for sid, cnt in hot_rows}
    hot_ids = [sid for sid, _ in hot_rows if sid not in exclude_ids][:HOT_RECALL_LIMIT]

    fresh_stmt = select(Song.id)
    if exclude_ids:
        fresh_stmt = fresh_stmt.where(Song.id.not_in(exclude_ids))
    fresh_ids = list(
        await session.scalars(
            fresh_stmt.order_by(Song.release_time.desc().nulls_last(), Song.id.desc()).limit(
                FRESH_RECALL_LIMIT
            )
        )
    )
    return list(dict.fromkeys([*hot_ids, *fresh_ids])), hot_counts


async def _hydrate_candidates(
    session: AsyncSession,
    candidate_ids: list[int],
) -> tuple[list[dict], dict[int, set[int]], dict[int, set[int]]]:
    if not candidate_ids:
        return [], {}, {}
    rows = await repository.mappings(
        session,
        repository.song_selection()
        .add_columns(Song.artist_id.label("_artist_id"), Song.audio_key.label("_audio_key"))
        .where(Song.id.in_(candidate_ids)),
    )
    if not rows:
        return [], {}, {}
    for row in rows:
        row["artist_id"] = row.pop("_artist_id")
        row["has_audio"] = bool(row.pop("_audio_key") or row.get("audio_url"))

    hydrated_ids = [row["song_id"] for row in rows]
    song_styles: dict[int, set[int]] = {}
    for sid, style_id in (
        await session.execute(
            select(Genre.song_id, Genre.style_id).where(Genre.song_id.in_(hydrated_ids))
        )
    ).all():
        song_styles.setdefault(sid, set()).add(style_id)

    song_artists: dict[int, set[int]] = {}
    for sid, artist_id in (
        await session.execute(
            select(SongArtist.song_id, SongArtist.artist_id).where(
                SongArtist.song_id.in_(hydrated_ids)
            )
        )
    ).all():
        song_artists.setdefault(sid, set()).add(artist_id)

    return rows, song_styles, song_artists


def _strip_internal_fields(rows: list[dict]) -> list[dict]:
    return [{k: v for k, v in row.items() if k not in _INTERNAL_KEYS} for row in rows]


async def recommend_songs(
    session: AsyncSession,
    user_id: int | None,
    redis: Redis | None,
    *,
    limit: int = 20,
) -> list[dict]:
    """Recommend up to `limit` songs via 4-layer profile -> recall -> rank -> diversify."""
    now = datetime.now(UTC)
    profile = await build_user_profile(session, user_id, now=now) if user_id is not None else None
    exclude = profile.excluded_song_ids if profile else set()
    disliked = profile.disliked_song_ids if profile else set()

    personal_ids: list[int] = []
    cf_scores: dict[int, float] = {}
    if profile is not None and profile.has_preferences:
        personal_ids = await cached_personal_pool(session, redis, profile)
        cf_scores = await recall_itemcf_scores(session, profile)

    hot_fresh_ids, hot_counts = await recall_hot_and_fresh(
        session, exclude_ids=exclude, now=now
    )
    all_ids = list(dict.fromkeys([*personal_ids, *cf_scores.keys(), *hot_fresh_ids]))
    rows, song_styles, song_artists = await _hydrate_candidates(session, all_ids)
    exposed_ids = await get_exposed_ids(redis, user_id) if user_id is not None else set()

    personalized, exploration = score_candidates(
        rows,
        profile=profile,
        song_styles=song_styles,
        song_artists=song_artists,
        hot_counts=hot_counts,
        exposed_ids=exposed_ids,
        cf_scores=cf_scores,
        today=now.date(),
    )
    selected = diversify_and_select(personalized, exploration, limit=limit)
    result = _strip_internal_fields(selected)

    # Safety fallback when the catalogue has fewer than `limit` non-excluded songs.
    if len(result) < limit:
        chosen = {row["song_id"] for row in result}
        fb_stmt = repository.song_selection()
        if disliked:
            fb_stmt = fb_stmt.where(Song.id.not_in(disliked))
        fallback = await repository.mappings(
            session,
            fb_stmt.order_by(Song.release_time.desc().nulls_last(), Song.id.desc()).limit(limit),
        )
        for row in fallback:
            if row["song_id"] not in chosen:
                result.append(row)
                chosen.add(row["song_id"])
                if len(result) >= limit:
                    break

    if user_id is not None and result:
        await record_exposed_ids(redis, user_id, [row["song_id"] for row in result])
    return result


async def recommend_playlists(
    session: AsyncSession,
    user_id: int | None,
    *,
    limit: int = 10,
) -> list[dict]:
    """Recommend up to `limit` public playlists ranked by style preference + popularity."""
    fav_counts = (
        select(Favorite.playlist_id, func.count(Favorite.id).label("fav_count"))
        .where(Favorite.type == 1, Favorite.playlist_id.is_not(None))
        .group_by(Favorite.playlist_id)
        .subquery()
    )
    base = repository.playlist_selection().outerjoin(
        fav_counts, fav_counts.c.playlist_id == Playlist.id
    )
    popularity_order = (func.coalesce(fav_counts.c.fav_count, 0).desc(), Playlist.id.desc())

    rows: list[dict] = []
    fav_playlist_ids: list[int] = []
    if user_id is not None:
        fav_playlist_ids = list(
            await session.scalars(
                select(Favorite.playlist_id)
                .where(
                    Favorite.user_id == user_id,
                    Favorite.type == 1,
                    Favorite.playlist_id.is_not(None),
                )
                .distinct()
            )
        )
        preferred_styles: list[str] = []
        if fav_playlist_ids:
            preferred_styles.extend(
                await session.scalars(
                    select(Playlist.style)
                    .where(Playlist.id.in_(fav_playlist_ids), Playlist.style.is_not(None))
                    .distinct()
                )
            )
        profile = await build_user_profile(session, user_id)
        if profile.style_weights:
            top_style_ids = profile.top_style_ids()
            style_names = await session.scalars(
                select(Style.name).where(Style.id.in_(top_style_ids))
            )
            preferred_styles.extend(style_names)
        preferred_styles = list(dict.fromkeys(s for s in preferred_styles if s))
        if preferred_styles:
            stmt = base.where(
                or_(*(repository.equivalent(Playlist.style, name) for name in preferred_styles))
            )
            if fav_playlist_ids:
                stmt = stmt.where(Playlist.id.not_in(fav_playlist_ids))
            rows = await repository.mappings(session, stmt.order_by(*popularity_order).limit(limit))

    chosen = {row["playlist_id"] for row in rows}
    if len(rows) < limit:
        # First prefer public playlists the user hasn't favorited yet.
        non_fav_stmt = base
        if fav_playlist_ids:
            non_fav_stmt = non_fav_stmt.where(Playlist.id.not_in(fav_playlist_ids))
        for row in await repository.mappings(
            session, non_fav_stmt.order_by(*popularity_order).limit(limit)
        ):
            if row["playlist_id"] not in chosen:
                rows.append(row)
                chosen.add(row["playlist_id"])
                if len(rows) >= limit:
                    return rows

    if len(rows) < limit:
        for row in await repository.mappings(
            session, base.order_by(*popularity_order).limit(limit)
        ):
            if row["playlist_id"] not in chosen:
                rows.append(row)
                chosen.add(row["playlist_id"])
                if len(rows) >= limit:
                    break
    return rows
