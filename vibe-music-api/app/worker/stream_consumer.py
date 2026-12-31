"""Redis Streams consumer worker for persisting digital vinyl drop orders idempotently.

Run standalone with:
    uv run --locked python -m app.worker.stream_consumer --once
"""

import argparse
import asyncio
import logging
import socket
from datetime import datetime

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.streams import GROUP_DROP_ORDERS, STREAM_DROP_ORDERS, consume_batch
from app.services.drops import persist_drop_order

logger = logging.getLogger(__name__)


async def drain_drop_orders_once(
    session_factory,
    redis: Redis,
    *,
    consumer_name: str = "worker-1",
    count: int = 50,
    block_ms: int = 100,
    claim_idle_ms: int = 60_000,
) -> dict[str, int]:
    async def _handle(_msg_id: str, fields: dict[str, str]) -> None:
        order_no = fields["order_no"]
        drop_id = int(fields["drop_id"])
        user_id = int(fields["user_id"])
        created_raw = fields.get("created_at")
        created_at = datetime.fromisoformat(created_raw) if created_raw else None
        async with session_factory() as session:
            await persist_drop_order(
                session,
                order_no=order_no,
                drop_id=drop_id,
                user_id=user_id,
                created_at=created_at,
            )

    return await consume_batch(
        redis,
        STREAM_DROP_ORDERS,
        GROUP_DROP_ORDERS,
        consumer_name,
        _handle,
        count=count,
        block_ms=block_ms,
        claim_idle_ms=claim_idle_ms,
    )


async def run_worker(*, once: bool, consumer_name: str) -> None:
    settings = get_settings()
    engine = create_async_engine(settings.database_url, pool_pre_ping=True)
    redis = Redis.from_url(settings.redis_url, socket_connect_timeout=3, socket_timeout=5)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        while True:
            stats = await drain_drop_orders_once(
                session_factory,
                redis,
                consumer_name=consumer_name,
                block_ms=100 if once else 1000,
            )
            if stats["processed"] > 0 or once:
                logger.info("Stream consumer batch finished: %s", stats)
            if once:
                return
    finally:
        await redis.aclose()
        await engine.dispose()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="Consume Redis Stream drop orders into Postgres")
    parser.add_argument("--once", action="store_true", help="Consume one batch and exit")
    parser.add_argument("--consumer", default=socket.gethostname(), help="Consumer name in group")
    args = parser.parse_args()
    asyncio.run(run_worker(once=args.once, consumer_name=args.consumer))


if __name__ == "__main__":
    main()
