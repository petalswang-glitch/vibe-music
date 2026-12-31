"""Lightweight Redis Streams message queue helpers (Consumer Group, manual XACK, PEL claim)."""

import logging
from collections.abc import Awaitable, Callable

from redis.asyncio import Redis
from redis.exceptions import ResponseError

logger = logging.getLogger(__name__)

STREAM_DROP_ORDERS = "stream:v1:drop_orders"
GROUP_DROP_ORDERS = "cg:drop_orders"


def _decode_fields(raw: dict) -> dict[str, str]:
    decoded: dict[str, str] = {}
    for k, v in raw.items():
        ks = k.decode("utf-8", "ignore") if isinstance(k, bytes) else str(k)
        vs = v.decode("utf-8", "ignore") if isinstance(v, bytes) else str(v)
        decoded[ks] = vs
    return decoded


async def ensure_group(redis: Redis, stream: str, group: str) -> None:
    try:
        await redis.xgroup_create(stream, group, id="0", mkstream=True)
    except ResponseError as exc:
        if "BUSYGROUP" not in str(exc):
            raise


async def publish(
    redis: Redis,
    stream: str,
    fields: dict[str, str],
    *,
    maxlen: int = 10_000,
) -> str:
    msg_id = await redis.xadd(stream, fields, maxlen=maxlen, approximate=True)
    return msg_id.decode("utf-8", "ignore") if isinstance(msg_id, bytes) else str(msg_id)


async def consume_batch(
    redis: Redis,
    stream: str,
    group: str,
    consumer: str,
    handler: Callable[[str, dict[str, str]], Awaitable[None]],
    *,
    count: int = 20,
    block_ms: int = 200,
    claim_idle_ms: int = 60_000,
) -> dict[str, int]:
    """Read pending (XAUTOCLAIM) and new (XREADGROUP) entries, invoking handler before XACK."""
    await ensure_group(redis, stream, group)
    stats = {"processed": 0, "acked": 0, "failed": 0, "reclaimed": 0}

    # 1. Reclaim stuck pending entries from crashed consumers (PEL recovery).
    try:
        claimed = await redis.xautoclaim(
            stream, group, consumer, min_idle_time=claim_idle_ms, start_id="0-0", count=count
        )
        pending_entries = (
            claimed[1] if isinstance(claimed, (list, tuple)) and len(claimed) > 1 else []
        )
    except ResponseError:
        pending_entries = []

    for raw_id, raw_fields in pending_entries:
        msg_id = raw_id.decode("utf-8", "ignore") if isinstance(raw_id, bytes) else str(raw_id)
        fields = _decode_fields(raw_fields)
        stats["processed"] += 1
        stats["reclaimed"] += 1
        try:
            await handler(msg_id, fields)
            await redis.xack(stream, group, msg_id)
            stats["acked"] += 1
        except Exception:
            logger.exception("Failed to process reclaimed stream message %s", msg_id)
            stats["failed"] += 1

    # 2. Consume fresh entries assigned to this consumer group.
    response = await redis.xreadgroup(
        group, consumer, {stream: ">"}, count=count, block=block_ms
    )
    for _stream_name, entries in response or ():
        for raw_id, raw_fields in entries:
            msg_id = raw_id.decode("utf-8", "ignore") if isinstance(raw_id, bytes) else str(raw_id)
            fields = _decode_fields(raw_fields)
            stats["processed"] += 1
            try:
                await handler(msg_id, fields)
                await redis.xack(stream, group, msg_id)
                stats["acked"] += 1
            except Exception:
                logger.exception("Failed to process stream message %s", msg_id)
                stats["failed"] += 1

    return stats
