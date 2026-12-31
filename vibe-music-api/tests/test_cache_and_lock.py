"""Integration tests for RedisDistributedLock, MultiLevelCache, and atomic favorites."""

import asyncio
import json
import time

from test_account import account as account
from test_account import bearer, login
from test_recommendation import library as library

from app.core.cache import NULL_SENTINEL, MultiLevelCache
from app.core.distributed_lock import RedisDistributedLock


async def test_distributed_lock_mutex_ownership_and_watchdog_renewal(account):
    redis = account["redis"]
    key = f"res-{account['tag']}"
    lock_a = RedisDistributedLock(redis, key, ttl_ms=1000, auto_renew=True)
    lock_b = RedisDistributedLock(redis, key, ttl_ms=1000, auto_renew=False)

    assert await lock_a.acquire() is True
    assert await lock_b.acquire() is False

    # Non-owner cannot delete lock A's key
    lock_b._acquired = True
    assert await lock_b.release() is False
    assert await redis.get(lock_a.key) is not None

    # Watchdog keeps lock A alive past its initial 1000ms TTL
    await asyncio.sleep(1.15)
    raw = await redis.get(lock_a.key)
    assert raw is not None and raw.decode() == lock_a.token

    assert await lock_a.release() is True
    assert await redis.get(lock_a.key) is None


async def test_multilevel_cache_penetration_breakdown_logical_and_invalidate(account):
    redis = account["redis"]
    tag = account["tag"]
    cache = MultiLevelCache(redis)
    try:
        # 1. Penetration guard (null sentinel)
        miss_calls = 0

        async def load_missing():
            nonlocal miss_calls
            miss_calls += 1
            return None

        null_key = f"cache:test:null:{tag}"
        assert await cache.get_or_load(null_key, load_missing, null_ttl=30) is None
        cache.l1.clear()
        assert await cache.get_or_load(null_key, load_missing, null_ttl=30) is None
        assert miss_calls == 1
        assert (await redis.get(null_key)).decode() == NULL_SENTINEL

        # 2. Breakdown guard (20 concurrent callers -> single DB load via mutex)
        hot_calls = 0

        async def load_hot():
            nonlocal hot_calls
            hot_calls += 1
            await asyncio.sleep(0.05)
            return {"id": 42, "title": "Hot Track"}

        hot_key = f"cache:test:hot:{tag}"
        results = await asyncio.gather(
            *[cache.get_or_load(hot_key, load_hot, l1_ttl=10, l2_ttl=300) for _ in range(20)]
        )
        assert all(r == {"id": 42, "title": "Hot Track"} for r in results)
        assert hot_calls == 1

        # L1 hit + L2 hit without DB reload
        assert await cache.get_or_load(hot_key, load_hot) == {"id": 42, "title": "Hot Track"}
        cache.l1.clear()
        assert await cache.get_or_load(hot_key, load_hot) == {"id": 42, "title": "Hot Track"}
        assert hot_calls == 1

        # Invalidate + delayed double-delete
        await cache.invalidate(hot_key, delay_ms=30)
        assert await redis.get(hot_key) is None
        await asyncio.sleep(0.06)
        assert await redis.get(hot_key) is None

        # 3. Logical expire: returns stale immediately and refreshes in background
        logic_key = f"cache:test:logical:{tag}"
        stale = {"expire_at": time.time() - 5, "data": [{"rank": 1, "v": "old"}]}
        await redis.set(logic_key, json.dumps(stale), ex=300)

        async def load_fresh():
            return [{"rank": 1, "v": "new"}]

        first = await cache.get_or_load_logical(logic_key, load_fresh, logical_ttl=60)
        assert first == [{"rank": 1, "v": "old"}]
        await asyncio.sleep(0.05)
        cache.l1.clear()
        second = await cache.get_or_load_logical(logic_key, load_fresh, logical_ttl=60)
        assert second == [{"rank": 1, "v": "new"}]
    finally:
        await cache.close()


async def test_song_detail_cache_keeps_comments_and_like_status_fresh(account, library):
    songs, _ = library
    client, redis = account["client"], account["redis"]
    token = await login(account)
    song_id = songs[1].id

    # First fetch caches static metadata in Redis
    res1 = (await client.get(f"/song/getSongDetail/{song_id}", headers=bearer(token))).json()[
        "data"
    ]
    assert res1["songId"] == song_id and res1["likeStatus"] in (0, None)
    assert await redis.get(f"cache:song:meta:v1:{song_id}") is not None

    # Atomic favorite (no Select-then-Insert) + duplicate rejected cleanly
    fav_url = "/favorite/collectSong"
    ok = (await client.post(fav_url, params={"songId": song_id}, headers=bearer(token))).json()
    dup = (await client.post(fav_url, params={"songId": song_id}, headers=bearer(token))).json()
    assert ok["code"] == 0 and dup["code"] != 0

    # Cached song metadata still returns fresh likeStatus=1 (动静分离)
    res2 = (await client.get(f"/song/getSongDetail/{song_id}", headers=bearer(token))).json()[
        "data"
    ]
    assert res2["likeStatus"] == 1
