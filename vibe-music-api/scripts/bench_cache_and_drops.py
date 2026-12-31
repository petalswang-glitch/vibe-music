"""Reproducible local concurrency benchmark for L1+L2 Cache and Lua Digital Vinyl Drops.

Run with:
    vibe-music-api/.venv/Scripts/python.exe vibe-music-api/scripts/bench_cache_and_drops.py
"""

import asyncio
import statistics
import time
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.cache import MultiLevelCache
from app.core.config import get_settings
from app.models import Song
from app.repositories import catalogue as repository
from app.services.drops import CLAIM_DROP_LUA


def _pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(len(ordered) * p) - 1))
    return ordered[idx]


async def bench_cache(session_factory, redis: Redis, song_id: int, concurrency: int = 200):
    # 1. Direct PostgreSQL baseline
    db_lat: list[float] = []
    t0 = time.perf_counter()

    async def hit_db():
        s = time.perf_counter()
        async with session_factory() as sess:
            await repository.song_meta(sess, song_id)
        db_lat.append((time.perf_counter() - s) * 1000)

    await asyncio.gather(*[hit_db() for _ in range(concurrency)])
    db_elapsed = time.perf_counter() - t0

    # 2. L1 + L2 MultiLevelCache (cold -> warm across 200 concurrent readers)
    cache = MultiLevelCache(redis)
    cache_key = f"bench:song:meta:{song_id}"
    await redis.delete(cache_key)
    cache_lat: list[float] = []
    db_calls = 0

    async def loader():
        nonlocal db_calls
        db_calls += 1
        async with session_factory() as sess:
            return await repository.song_meta(sess, song_id)

    t1 = time.perf_counter()

    async def hit_cache():
        s = time.perf_counter()
        await cache.get_or_load(cache_key, loader, l1_ttl=20.0, l2_ttl=120)
        cache_lat.append((time.perf_counter() - s) * 1000)

    await asyncio.gather(*[hit_cache() for _ in range(concurrency)])
    cache_elapsed = time.perf_counter() - t1

    # 3. Warm L1+L2 steady-state (200 concurrent readers)
    warm_lat: list[float] = []
    t2 = time.perf_counter()

    async def hit_warm():
        s = time.perf_counter()
        await cache.get_or_load(cache_key, loader, l1_ttl=20.0, l2_ttl=120)
        warm_lat.append((time.perf_counter() - s) * 1000)

    await asyncio.gather(*[hit_warm() for _ in range(concurrency)])
    warm_elapsed = time.perf_counter() - t2
    await cache.close()
    await redis.delete(cache_key)

    print(
        f"[Cache {concurrency} concurrent] "
        f"Direct PG: {concurrency / db_elapsed:.0f} req/s "
        f"(avg {statistics.mean(db_lat):.2f}ms, P99 {_pct(db_lat, 0.99):.2f}ms)"
    )
    print(
        f"[Cache {concurrency} cold burst] "
        f"L1+L2 Mutex: {concurrency / cache_elapsed:.0f} req/s "
        f"(db_loads={db_calls}, avg {statistics.mean(cache_lat):.2f}ms, "
        f"P99 {_pct(cache_lat, 0.99):.2f}ms)"
    )
    print(
        f"[Cache {concurrency} warm steady] "
        f"L1+L2 Hit: {concurrency / warm_elapsed:.0f} req/s "
        f"(avg {statistics.mean(warm_lat):.2f}ms, P99 {_pct(warm_lat, 0.99):.2f}ms)"
    )


async def bench_drops(redis: Redis, total_stock: int = 50, racers: int = 300):
    s_key = "bench:drop:stock"
    u_key = "bench:drop:users"
    q_key = "bench:drop:stream"
    await redis.delete(s_key, u_key, q_key)
    await redis.set(s_key, total_stock, ex=60)
    now_iso = datetime.now(UTC).isoformat()
    lat: list[float] = []

    async def race(uid: int) -> int:
        s = time.perf_counter()
        code = int(
            await redis.eval(
                CLAIM_DROP_LUA, 3, s_key, u_key, q_key, str(uid), "999", f"B{uid}", now_iso
            )
        )
        lat.append((time.perf_counter() - s) * 1000)
        return code

    t0 = time.perf_counter()
    # Include 50 duplicate requests from users 1..50 alongside 250 distinct racers
    user_ids = list(range(1, 251)) + list(range(1, 51))
    codes = await asyncio.gather(*[race(uid) for uid in user_ids[:racers]])
    elapsed = time.perf_counter() - t0
    rem = int(await redis.get(s_key))
    stream_len = int(await redis.xlen(q_key))
    await redis.delete(s_key, u_key, q_key)

    print(
        f"[Drop Lua {racers} concurrent -> {total_stock} stock] "
        f"QPS={racers / elapsed:.0f} req/s, "
        f"winners={codes.count(0)}, sold_out={codes.count(1)}, dup_blocked={codes.count(2)}, "
        f"remaining={rem}, stream_enqueued={stream_len}, "
        f"P99={_pct(lat, 0.99):.2f}ms"
    )


async def main() -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_size=20, max_overflow=20)
    redis = Redis.from_url(settings.redis_url)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            song_id = await session.scalar(select(Song.id).limit(1))
        if song_id is None:
            print("No songs found in database; skipping cache benchmark.")
        else:
            await bench_cache(session_factory, redis, int(song_id))
        await bench_drops(redis)
    finally:
        await redis.aclose()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
