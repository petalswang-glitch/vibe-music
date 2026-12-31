"""High-concurrency limited digital vinyl drops (Redis Lua + Streams + idempotent DB writer)."""

import uuid
from datetime import UTC, datetime

from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.distributed_lock import RedisDistributedLock
from app.core.security import BusinessError
from app.core.streams import STREAM_DROP_ORDERS
from app.models import DigitalDrop, DropOrder

STOCK_TTL_SECONDS = 7 * 24 * 3600

# Atomic pre-check & enqueue:
#   -1: stock not warmed up in Redis
#    0: success (stock decremented, user recorded, order pushed to Redis Stream)
#    1: sold out
#    2: user already claimed (one-per-user)
CLAIM_DROP_LUA = """
local stock = redis.call('GET', KEYS[1])
if not stock then
    return -1
end
if redis.call('SISMEMBER', KEYS[2], ARGV[1]) == 1 then
    return 2
end
if tonumber(stock) <= 0 then
    return 1
end
redis.call('DECR', KEYS[1])
redis.call('SADD', KEYS[2], ARGV[1])
redis.call(
    'XADD', KEYS[3], 'MAXLEN', '~', '10000', '*',
    'order_no', ARGV[3],
    'drop_id', ARGV[2],
    'user_id', ARGV[1],
    'created_at', ARGV[4]
)
return 0
"""


def stock_key(drop_id: int) -> str:
    return f"drop:stock:v1:{drop_id}"


def users_key(drop_id: int) -> str:
    return f"drop:users:v1:{drop_id}"


async def warmup_drop_redis(session: AsyncSession, redis: Redis, drop: DigitalDrop) -> None:
    """Hydrate Redis stock counter and already-claimed user set from PostgreSQL."""
    existing_users = list(
        await session.scalars(select(DropOrder.user_id).where(DropOrder.drop_id == drop.id))
    )
    pipe = redis.pipeline()
    pipe.set(stock_key(drop.id), int(drop.remaining_stock), ex=STOCK_TTL_SECONDS)
    pipe.delete(users_key(drop.id))
    if existing_users:
        pipe.sadd(users_key(drop.id), *[str(uid) for uid in existing_users])
        pipe.expire(users_key(drop.id), STOCK_TTL_SECONDS)
    await pipe.execute()


async def claim_drop(
    session: AsyncSession,
    redis: Redis | None,
    *,
    user_id: int,
    drop_id: int,
) -> dict[str, object]:
    """Claim one limited digital vinyl via Redis Lua + Stream (falls back to DB if no Redis)."""
    drop = await session.get(DigitalDrop, drop_id)
    if drop is None:
        raise BusinessError("活动不存在")
    now = datetime.now(UTC)
    if now < drop.starts_at:
        raise BusinessError("活动尚未开始")
    if now > drop.ends_at:
        raise BusinessError("活动已结束")

    order_no = f"VD{now.strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:10].upper()}"
    if redis is None:
        ok = await persist_drop_order(
            session, order_no=order_no, drop_id=drop_id, user_id=user_id, created_at=now
        )
        if not ok:
            raise BusinessError("抢领失败或已领取")
        return {"orderNo": order_no, "dropId": drop_id, "status": "confirmed"}

    code = int(
        await redis.eval(
            CLAIM_DROP_LUA,
            3,
            stock_key(drop_id),
            users_key(drop_id),
            STREAM_DROP_ORDERS,
            str(user_id),
            str(drop_id),
            order_no,
            now.isoformat(),
        )
    )
    if code == -1:
        async with RedisDistributedLock(redis, f"drop:warmup:{drop_id}", ttl_ms=5_000) as locked:
            if locked:
                fresh_drop = await session.get(DigitalDrop, drop_id)
                if fresh_drop is not None:
                    await warmup_drop_redis(session, redis, fresh_drop)
        code = int(
            await redis.eval(
                CLAIM_DROP_LUA,
                3,
                stock_key(drop_id),
                users_key(drop_id),
                STREAM_DROP_ORDERS,
                str(user_id),
                str(drop_id),
                order_no,
                now.isoformat(),
            )
        )

    if code == 2:
        raise BusinessError("每人限领 1 份，请勿重复领取")
    if code == 1:
        raise BusinessError("已被抢光，下次早点来")
    if code != 0:
        raise BusinessError("系统繁忙，请稍后重试")
    return {"orderNo": order_no, "dropId": drop_id, "status": "queued"}


async def persist_drop_order(
    session: AsyncSession,
    *,
    order_no: str,
    drop_id: int,
    user_id: int,
    created_at: datetime | None = None,
) -> bool:
    """Idempotent DB writer: unique (drop_id, user_id) + optimistic stock decrement."""
    ts = created_at or datetime.now(UTC)
    inserted = await session.scalar(
        insert(DropOrder)
        .values(
            order_no=order_no,
            drop_id=drop_id,
            user_id=user_id,
            status="confirmed",
            created_at=ts,
        )
        .on_conflict_do_nothing(index_elements=[DropOrder.drop_id, DropOrder.user_id])
        .returning(DropOrder.id)
    )
    if inserted is None:
        # Duplicate delivery / already persisted -> idempotent no-op.
        await session.rollback()
        return False

    updated = await session.execute(
        update(DigitalDrop)
        .where(DigitalDrop.id == drop_id, DigitalDrop.remaining_stock > 0)
        .values(remaining_stock=DigitalDrop.remaining_stock - 1)
    )
    if not updated.rowcount:
        await session.rollback()
        return False
    await session.commit()
    return True


async def list_drops(session: AsyncSession, user_id: int | None) -> list[dict]:
    drops = list(
        await session.scalars(select(DigitalDrop).order_by(DigitalDrop.id.desc()).limit(50))
    )
    claimed_ids: set[int] = set()
    if user_id is not None and drops:
        claimed_ids = set(
            await session.scalars(
                select(DropOrder.drop_id).where(
                    DropOrder.user_id == user_id,
                    DropOrder.drop_id.in_([d.id for d in drops]),
                )
            )
        )
    return [
        {
            "dropId": d.id,
            "albumId": d.album_id,
            "title": d.title,
            "subtitle": d.subtitle,
            "coverUrl": d.cover_url,
            "totalStock": d.total_stock,
            "remainingStock": d.remaining_stock,
            "startsAt": d.starts_at.isoformat(),
            "endsAt": d.ends_at.isoformat(),
            "claimedByMe": d.id in claimed_ids,
        }
        for d in drops
    ]


async def list_user_orders(session: AsyncSession, user_id: int) -> list[dict]:
    rows = (
        await session.execute(
            select(
                DropOrder.id,
                DropOrder.order_no,
                DropOrder.drop_id,
                DropOrder.status,
                DropOrder.created_at,
                DigitalDrop.title,
                DigitalDrop.cover_url,
            )
            .join(DigitalDrop, DigitalDrop.id == DropOrder.drop_id)
            .where(DropOrder.user_id == user_id)
            .order_by(DropOrder.created_at.desc(), DropOrder.id.desc())
        )
    ).mappings().all()
    return [
        {
            "orderId": r["id"],
            "orderNo": r["order_no"],
            "dropId": r["drop_id"],
            "title": r["title"],
            "coverUrl": r["cover_url"],
            "status": r["status"],
            "createdAt": r["created_at"].isoformat(),
        }
        for r in rows
    ]
