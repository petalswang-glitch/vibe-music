"""Async Redis distributed lock with UUID ownership, Lua unlock, and Watchdog auto-renewal."""

import asyncio
import contextlib
import logging
import uuid

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

UNLOCK_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""

RENEW_LUA = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('PEXPIRE', KEYS[1], ARGV[2])
end
return 0
"""


class RedisDistributedLock:
    """Distributed mutex backed by Redis SET NX PX + Lua ownership check + Watchdog renewal."""

    def __init__(
        self,
        redis: Redis | None,
        resource: str,
        *,
        ttl_ms: int = 10_000,
        auto_renew: bool = True,
        key_prefix: str = "lock:v1:",
    ) -> None:
        self._redis = redis
        self.key = f"{key_prefix}{resource}"
        self.ttl_ms = max(1_000, ttl_ms)
        self.auto_renew = auto_renew
        self.token = uuid.uuid4().hex
        self._acquired = False
        self._watchdog_task: asyncio.Task[None] | None = None

    @property
    def acquired(self) -> bool:
        return self._acquired

    async def acquire(self, *, wait_timeout_ms: int = 0, retry_interval_ms: int = 25) -> bool:
        if self._redis is None:
            return False
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0, wait_timeout_ms) / 1000.0
        while True:
            try:
                ok = await self._redis.set(self.key, self.token, nx=True, px=self.ttl_ms)
            except RedisError:
                logger.warning("Distributed lock acquire failed for %s", self.key)
                return False
            if ok:
                self._acquired = True
                if self.auto_renew:
                    self._watchdog_task = asyncio.create_task(self._watchdog_loop())
                return True
            if wait_timeout_ms <= 0 or loop.time() >= deadline:
                return False
            await asyncio.sleep(retry_interval_ms / 1000.0)

    async def _watchdog_loop(self) -> None:
        interval = max(0.2, (self.ttl_ms / 3.0) / 1000.0)
        try:
            while self._acquired and self._redis is not None:
                await asyncio.sleep(interval)
                if not self._acquired:
                    return
                try:
                    renewed = await self._redis.eval(
                        RENEW_LUA, 1, self.key, self.token, self.ttl_ms
                    )
                    if not renewed:
                        return
                except RedisError:
                    logger.warning("Watchdog renewal failed for %s", self.key)
                    return
        except asyncio.CancelledError:
            return

    async def release(self) -> bool:
        was_acquired = self._acquired
        self._acquired = False
        if self._watchdog_task is not None:
            self._watchdog_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watchdog_task
            self._watchdog_task = None
        if not was_acquired or self._redis is None:
            return False
        try:
            deleted = await self._redis.eval(UNLOCK_LUA, 1, self.key, self.token)
            return bool(deleted)
        except RedisError:
            logger.warning("Distributed lock release failed for %s", self.key)
            return False

    async def __aenter__(self) -> bool:
        return await self.acquire()

    async def __aexit__(self, exc_type, exc, tb) -> None:
        await self.release()
