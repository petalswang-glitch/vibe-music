"""L1 local LRU+TTL cache + L2 Redis Cache-Aside with anti-penetration/breakdown/avalanche."""

import asyncio
import contextlib
import json
import logging
import random
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.distributed_lock import RedisDistributedLock

logger = logging.getLogger(__name__)

NULL_SENTINEL = "__NULL__"
INVALIDATE_CHANNEL = "cache:invalidate:v1"
_MISS = object()


class LocalTTLCache:
    """Bounded in-process LRU + TTL cache (L1)."""

    def __init__(self, *, max_size: int = 512) -> None:
        self.max_size = max(16, max_size)
        self._store: OrderedDict[str, tuple[float, Any]] = OrderedDict()

    def get(self, key: str) -> Any:
        entry = self._store.get(key)
        if entry is None:
            return _MISS
        expires_at, value = entry
        if time.monotonic() >= expires_at:
            self._store.pop(key, None)
            return _MISS
        self._store.move_to_end(key)
        return value

    def set(self, key: str, value: Any, ttl_seconds: float) -> None:
        if ttl_seconds <= 0:
            return
        self._store[key] = (time.monotonic() + ttl_seconds, value)
        self._store.move_to_end(key)
        while len(self._store) > self.max_size:
            self._store.popitem(last=False)

    def delete(self, key: str) -> None:
        self._store.pop(key, None)

    def clear(self) -> None:
        self._store.clear()


class MultiLevelCache:
    """Two-level cache: L1 LocalTTLCache + L2 Redis with mutex/logical-expire & double-delete."""

    def __init__(self, redis: Redis | None, *, l1_max_size: int = 512) -> None:
        self.redis = redis
        self.l1 = LocalTTLCache(max_size=l1_max_size)
        self._bg_tasks: set[asyncio.Task[Any]] = set()
        self._pubsub_task: asyncio.Task[None] | None = None

    def _track_task(self, task: asyncio.Task[Any]) -> None:
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    def start_invalidation_listener(self) -> None:
        if self.redis is None or self._pubsub_task is not None:
            return
        self._pubsub_task = asyncio.create_task(self._listen_invalidations())

    async def _listen_invalidations(self) -> None:
        if self.redis is None:
            return
        pubsub = self.redis.pubsub()
        try:
            await pubsub.subscribe(INVALIDATE_CHANNEL)
            async for message in pubsub.listen():
                if message.get("type") != "message":
                    continue
                raw = message.get("data")
                key = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else str(raw)
                if key:
                    self.l1.delete(key)
        except asyncio.CancelledError:
            pass
        except RedisError:
            logger.warning("Cache invalidation PubSub stopped due to Redis error")
        finally:
            with contextlib.suppress(Exception):
                await pubsub.unsubscribe(INVALIDATE_CHANNEL)
                await pubsub.aclose()

    async def close(self) -> None:
        if self._pubsub_task is not None:
            self._pubsub_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._pubsub_task
            self._pubsub_task = None
        for task in list(self._bg_tasks):
            task.cancel()
        for task in list(self._bg_tasks):
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._bg_tasks.clear()
        self.l1.clear()


    async def _read_l2(self, key: str) -> Any:
        if self.redis is None:
            return _MISS
        try:
            raw = await self.redis.get(key)
        except RedisError:
            logger.warning("L2 cache read failed for %s; falling back", key)
            return _MISS
        if raw is None:
            return _MISS
        text = raw.decode("utf-8", "ignore") if isinstance(raw, bytes) else str(raw)
        if text == NULL_SENTINEL:
            return NULL_SENTINEL
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return _MISS

    async def _write_l2(self, key: str, value: Any, ttl_seconds: int) -> None:
        if self.redis is None:
            return
        payload = NULL_SENTINEL if value is NULL_SENTINEL else json.dumps(value, default=str)
        try:
            await self.redis.set(key, payload, ex=max(1, ttl_seconds))
        except RedisError:
            logger.warning("L2 cache write failed for %s; continuing", key)

    async def get_or_load(
        self,
        key: str,
        loader: Callable[[], Awaitable[Any]],
        *,
        l1_ttl: float = 20.0,
        l2_ttl: int = 600,
        jitter: int = 120,
        null_ttl: int = 60,
        use_mutex: bool = True,
    ) -> Any:
        """Cache-Aside read with L1->L2->Mutex rebuild, null sentinel, and jittered TTL."""
        hit = self.l1.get(key)
        if hit is not _MISS:
            return None if hit is NULL_SENTINEL else hit

        l2_val = await self._read_l2(key)
        if l2_val is not _MISS:
            self.l1.set(key, l2_val, l1_ttl if l2_val is not NULL_SENTINEL else min(l1_ttl, 10.0))
            return None if l2_val is NULL_SENTINEL else l2_val

        # Breakdown guard: only one caller rebuilds hot key via RedisDistributedLock.
        lock = (
            RedisDistributedLock(self.redis, f"cache:{key}", ttl_ms=5_000, auto_renew=False)
            if (use_mutex and self.redis is not None)
            else None
        )
        if lock is not None:
            acquired = await lock.acquire(wait_timeout_ms=0)
            if not acquired:
                for _ in range(4):
                    await asyncio.sleep(0.025)
                    retry_val = await self._read_l2(key)
                    if retry_val is not _MISS:
                        self.l1.set(key, retry_val, l1_ttl)
                        return None if retry_val is NULL_SENTINEL else retry_val
                # Fallback to loader so request never hangs even if lock holder stalled.
                return await loader()
            try:
                # Double-check L2 after acquiring lock.
                again = await self._read_l2(key)
                if again is not _MISS:
                    self.l1.set(key, again, l1_ttl)
                    return None if again is NULL_SENTINEL else again
                return await self._load_and_store(
                    key, loader, l1_ttl=l1_ttl, l2_ttl=l2_ttl, jitter=jitter, null_ttl=null_ttl
                )
            finally:
                await lock.release()

        return await self._load_and_store(
            key, loader, l1_ttl=l1_ttl, l2_ttl=l2_ttl, jitter=jitter, null_ttl=null_ttl
        )

    async def _load_and_store(
        self,
        key: str,
        loader: Callable[[], Awaitable[Any]],
        *,
        l1_ttl: float,
        l2_ttl: int,
        jitter: int,
        null_ttl: int,
    ) -> Any:
        data = await loader()
        if data is None:
            await self._write_l2(key, NULL_SENTINEL, null_ttl)
            self.l1.set(key, NULL_SENTINEL, min(l1_ttl, 10.0))
            return None
        ttl = l2_ttl + (random.randint(0, jitter) if jitter > 0 else 0)
        await self._write_l2(key, data, ttl)
        self.l1.set(key, data, l1_ttl)
        return data

    async def get_or_load_logical(
        self,
        key: str,
        loader: Callable[[], Awaitable[Any]],
        *,
        l1_ttl: float = 15.0,
        logical_ttl: int = 120,
        hard_ttl: int = 3600,
        refresh_async: bool = True,
    ) -> Any:
        """Logical-expire cache for ultra-hot keys (charts): return stale immediately & refresh."""
        hit = self.l1.get(key)
        if hit is not _MISS:
            return hit

        envelope = await self._read_l2(key)
        now = time.time()
        if isinstance(envelope, dict) and "data" in envelope and "expire_at" in envelope:
            data = envelope["data"]
            if now < float(envelope["expire_at"]):
                self.l1.set(key, data, l1_ttl)
                return data
            # Logically expired: return stale data immediately and trigger single-winner refresh.
            if self.redis is not None and refresh_async:
                lock = RedisDistributedLock(
                    self.redis, f"logical:{key}", ttl_ms=5_000, auto_renew=False
                )
                if await lock.acquire():
                    async def _refresh() -> None:
                        try:
                            fresh = await loader()
                            payload = {"expire_at": time.time() + logical_ttl, "data": fresh}
                            await self._write_l2(key, payload, hard_ttl)
                            self.l1.set(key, fresh, l1_ttl)
                        except Exception:
                            logger.warning("Logical refresh failed for %s", key)
                        finally:
                            await lock.release()

                    self._track_task(asyncio.create_task(_refresh()))
            return data

        fresh = await loader()
        payload = {"expire_at": now + logical_ttl, "data": fresh}
        await self._write_l2(key, payload, hard_ttl)
        self.l1.set(key, fresh, l1_ttl)
        return fresh

    async def invalidate(self, key: str, *, delay_ms: int = 500) -> None:
        """Active L1+L2 delete, PubSub L1 eviction, and optional delayed double-delete."""
        self.l1.delete(key)
        if self.redis is None:
            return
        try:
            await self.redis.delete(key)
            await self.redis.publish(INVALIDATE_CHANNEL, key)
        except RedisError:
            logger.warning("Cache invalidate failed for %s", key)
            return

        if delay_ms > 0:
            async def _delayed() -> None:
                try:
                    await asyncio.sleep(delay_ms / 1000.0)
                    self.l1.delete(key)
                    if self.redis is not None:
                        await self.redis.delete(key)
                except (asyncio.CancelledError, RedisError):
                    return

            self._track_task(asyncio.create_task(_delayed()))


def get_cache(request) -> MultiLevelCache | None:
    state = getattr(getattr(request, "app", None), "state", None)
    if state is None:
        return None
    cache = getattr(state, "cache", None)
    if cache is None:
        redis = getattr(state, "redis", None)
        if redis is not None:
            cache = MultiLevelCache(redis)
            state.cache = cache
    return cache
