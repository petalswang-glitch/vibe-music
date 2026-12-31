"""Offline ItemCF similarity worker computing co-occurrence neighbors into tb_song_similarity.

Run standalone with:
    uv run --locked python -m app.worker.song_similarity --once
"""

import argparse
import asyncio
import logging
import math
from collections import defaultdict
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import delete, insert, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.distributed_lock import RedisDistributedLock
from app.models import Favorite, ListeningHistory, PlaylistBinding, SongSimilarity

logger = logging.getLogger(__name__)

DEFAULT_TOP_K = 30
MAX_BASKET_SIZE = 200
WEIGHT_FAVORITE_BASKET = 1.0
WEIGHT_PLAYLIST_BASKET = 0.8
WEIGHT_HISTORY_BASKET = 0.5
INSERT_CHUNK_SIZE = 1000


def compute_item_similarities(
    baskets: list[tuple[set[int], float]],
    *,
    top_k: int = DEFAULT_TOP_K,
    min_co_count: int = 1,
) -> list[tuple[int, int, float, int]]:
    """Compute IUF-penalized cosine similarities for co-occurring song pairs.

    Each basket is ``(song_ids, source_weight)``. Larger baskets are damped by
    ``1 / log2(1 + len(basket))`` so mega-playlists do not dominate similarity.
    Returns rows of ``(song_id, similar_song_id, score, co_count)``.
    """
    if top_k <= 0 or not baskets:
        return []

    item_norm: dict[int, float] = defaultdict(float)
    pair_weight: dict[tuple[int, int], float] = defaultdict(float)
    pair_count: dict[tuple[int, int], int] = defaultdict(int)

    for raw_songs, source_weight in baskets:
        if source_weight <= 0 or len(raw_songs) < 2:
            continue
        songs = sorted(raw_songs)[:MAX_BASKET_SIZE]
        n = len(songs)
        iuf = source_weight / math.log2(1.0 + n)
        for song_id in songs:
            item_norm[song_id] += source_weight
        for idx in range(n):
            a = songs[idx]
            for jdx in range(idx + 1, n):
                b = songs[jdx]
                key = (a, b)
                pair_weight[key] += iuf
                pair_count[key] += 1

    neighbors: dict[int, list[tuple[float, int, int]]] = defaultdict(list)
    for (a, b), co_w in pair_weight.items():
        cnt = pair_count[(a, b)]
        if cnt < min_co_count:
            continue
        denom = math.sqrt(item_norm[a] * item_norm[b])
        if denom <= 0:
            continue
        score = min(1.0, round(co_w / denom, 6))
        if score <= 0:
            continue
        neighbors[a].append((score, cnt, b))
        neighbors[b].append((score, cnt, a))

    results: list[tuple[int, int, float, int]] = []
    for song_id, items in neighbors.items():
        items.sort(key=lambda row: (-row[0], -row[1], row[2]))
        for score, cnt, other_id in items[:top_k]:
            results.append((song_id, other_id, score, cnt))
    return results


async def _collect_baskets(session) -> list[tuple[set[int], float]]:
    baskets: list[tuple[set[int], float]] = []

    fav_groups: dict[int, set[int]] = defaultdict(set)
    for user_id, song_id in (
        await session.execute(
            select(Favorite.user_id, Favorite.song_id).where(
                Favorite.type == 0, Favorite.song_id.is_not(None)
            )
        )
    ).all():
        fav_groups[user_id].add(song_id)
    for songs in fav_groups.values():
        if len(songs) >= 2:
            baskets.append((songs, WEIGHT_FAVORITE_BASKET))

    pl_groups: dict[int, set[int]] = defaultdict(set)
    for playlist_id, song_id in (
        await session.execute(select(PlaylistBinding.playlist_id, PlaylistBinding.song_id))
    ).all():
        pl_groups[playlist_id].add(song_id)
    for songs in pl_groups.values():
        if len(songs) >= 2:
            baskets.append((songs, WEIGHT_PLAYLIST_BASKET))

    hist_groups: dict[int, set[int]] = defaultdict(set)
    for user_id, song_id in (
        await session.execute(
            select(ListeningHistory.user_id, ListeningHistory.song_id).where(
                ListeningHistory.play_count >= 1
            )
        )
    ).all():
        hist_groups[user_id].add(song_id)
    for songs in hist_groups.values():
        if len(songs) >= 2:
            baskets.append((songs, WEIGHT_HISTORY_BASKET))

    return baskets


async def rebuild_song_similarities(
    session,
    *,
    top_k: int = DEFAULT_TOP_K,
    min_co_count: int = 1,
    commit: bool = False,
) -> dict[str, int]:
    """Recompute and atomically replace tb_song_similarity rows."""
    baskets = await _collect_baskets(session)
    pairs = compute_item_similarities(baskets, top_k=top_k, min_co_count=min_co_count)
    now = datetime.now(UTC)

    await session.execute(delete(SongSimilarity))
    if pairs:
        payload = [
            {
                "song_id": song_id,
                "similar_song_id": similar_song_id,
                "score": score,
                "co_count": co_count,
                "updated_at": now,
            }
            for song_id, similar_song_id, score, co_count in pairs
        ]
        for start in range(0, len(payload), INSERT_CHUNK_SIZE):
            chunk = payload[start : start + INSERT_CHUNK_SIZE]
            await session.execute(insert(SongSimilarity), chunk)

    if commit:
        await session.commit()
    else:
        await session.flush()

    return {
        "baskets": len(baskets),
        "songs_covered": len({row[0] for row in pairs}),
        "pairs_written": len(pairs),
    }


async def run_worker(*, once: bool, interval_seconds: float, top_k: int) -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    redis = Redis.from_url(settings.redis_url, socket_connect_timeout=3, socket_timeout=3)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        while True:
            async with RedisDistributedLock(
                redis, "worker:itemcf", ttl_ms=30_000, auto_renew=True
            ) as acquired:
                if acquired:
                    async with session_factory() as session:
                        stats = await rebuild_song_similarities(session, top_k=top_k, commit=True)
                    logger.info("ItemCF similarity rebuild finished: %s", stats)
                else:
                    logger.info("Another ItemCF worker holds the lock; skipping cycle")
            if once:
                return
            await asyncio.sleep(interval_seconds)
    finally:
        await redis.aclose()
        await engine.dispose()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Rebuild ItemCF song similarity table")
    parser.add_argument("--once", action="store_true", help="Compute once and exit")
    parser.add_argument("--interval", type=float, default=3600.0, help="Seconds between rebuilds")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="Neighbors kept per song")
    args = parser.parse_args()
    asyncio.run(run_worker(once=args.once, interval_seconds=args.interval, top_k=args.top_k))


if __name__ == "__main__":
    main()
