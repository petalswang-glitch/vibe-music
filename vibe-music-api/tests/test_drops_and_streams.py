"""Integration tests for Redis Streams MQ and high-concurrency digital vinyl drops."""

import asyncio
from datetime import UTC, datetime, timedelta

from test_account import account as account
from test_account import bearer, login

from app.core.streams import GROUP_DROP_ORDERS, STREAM_DROP_ORDERS, consume_batch, publish
from app.models import DigitalDrop, DropOrder, User
from app.services.drops import CLAIM_DROP_LUA, persist_drop_order, stock_key, users_key


async def test_drop_lua_prevents_oversell_one_per_user_and_streams_idempotently(account):
    session, redis, client = account["session"], account["redis"], account["client"]
    now = datetime.now(UTC)
    tag = account["tag"]
    drop = DigitalDrop(
        title=f"Midnight Vinyl {tag}",
        subtitle="Limited 3 copies",
        total_stock=3,
        remaining_stock=3,
        starts_at=now - timedelta(minutes=5),
        ends_at=now + timedelta(hours=1),
        created_at=now,
    )
    session.add(drop)
    extra_users = [
        User(
            username=f"dropu{i}_{tag[:6]}",
            password="x" * 32,
            email=f"dropu{i}_{tag}@example.com",
            create_time=now,
            update_time=now,
            status=0,
        )
        for i in range(4)
    ]
    session.add_all(extra_users)
    await session.flush()

    # First HTTP claim triggers lazy warmup; duplicate claim is rejected immediately
    token0 = await login(account)
    first = await client.post(f"/v1/drops/{drop.id}/claim", headers=bearer(token0))
    assert first.status_code == 200 and first.json()["code"] == 0
    dup = await client.post(f"/v1/drops/{drop.id}/claim", headers=bearer(token0))
    assert dup.json()["code"] != 0

    # 4 remaining users (+ 1 duplicate user) race concurrently via atomic CLAIM_DROP_LUA
    async def race_lua(uid: int, suffix: str) -> int:
        return int(
            await redis.eval(
                CLAIM_DROP_LUA,
                3,
                stock_key(drop.id),
                users_key(drop.id),
                STREAM_DROP_ORDERS,
                str(uid),
                str(drop.id),
                f"ORD-{tag}-{uid}-{suffix}",
                now.isoformat(),
            )
        )

    codes = await asyncio.gather(
        race_lua(extra_users[0].id, "a"),
        race_lua(extra_users[0].id, "b"),  # duplicate of user 0
        race_lua(extra_users[1].id, "a"),
        race_lua(extra_users[2].id, "a"),
        race_lua(extra_users[3].id, "a"),
    )
    assert codes.count(0) == 2
    assert int(await redis.get(stock_key(drop.id))) == 0

    # Consume all 3 queued messages via Redis Streams Consumer Group + manual XACK
    persisted: list[dict[str, str]] = []

    async def handle_msg(_msg_id: str, fields: dict[str, str]) -> None:
        persisted.append(fields)
        ok = await persist_drop_order(
            session,
            order_no=fields["order_no"],
            drop_id=int(fields["drop_id"]),
            user_id=int(fields["user_id"]),
        )
        assert ok is True

    stats = await consume_batch(
        redis,
        STREAM_DROP_ORDERS,
        GROUP_DROP_ORDERS,
        "test-consumer-1",
        handle_msg,
        count=10,
        block_ms=50,
    )
    assert stats["processed"] == 3 and stats["acked"] == 3 and stats["failed"] == 0
    await session.refresh(drop)
    assert drop.remaining_stock == 0

    # Redelivering the exact same order message must be a safe idempotent no-op!
    replay = persisted[0]
    assert (
        await persist_drop_order(
            session,
            order_no=replay["order_no"] + "-DUP",
            drop_id=int(replay["drop_id"]),
            user_id=int(replay["user_id"]),
        )
        is False
    )
    await session.refresh(drop)
    assert drop.remaining_stock == 0

    # User 0 sees their claimed drop in GET /v1/drops & GET /v1/drops/mine
    mine = (await client.get("/v1/drops/mine", headers=bearer(token0))).json()["data"]
    assert len(mine) == 1 and mine[0]["dropId"] == drop.id
    listing = (await client.get("/v1/drops", headers=bearer(token0))).json()["data"]
    row = next(item for item in listing if item["dropId"] == drop.id)
    assert row["claimedByMe"] is True and row["remainingStock"] == 0


async def test_stream_pel_xautoclaim_recovers_failed_consumer_message(account):
    redis = account["redis"]
    stream = f"stream:test:pel:{account['tag']}"
    group = "cg:test"
    await publish(redis, stream, {"k": "v1"})

    async def fail_once(_msg_id: str, _fields: dict[str, str]) -> None:
        raise RuntimeError("simulated crash before ACK")

    first = await consume_batch(
        redis, stream, group, "worker-dead", fail_once, count=5, block_ms=50
    )
    assert first["processed"] == 1 and first["failed"] == 1 and first["acked"] == 0

    recovered: list[dict[str, str]] = []

    async def succeed(_msg_id: str, fields: dict[str, str]) -> None:
        recovered.append(fields)

    second = await consume_batch(
        redis,
        stream,
        group,
        "worker-alive",
        succeed,
        count=5,
        block_ms=50,
        claim_idle_ms=0,
    )
    assert second["reclaimed"] == 1 and second["acked"] == 1
    assert recovered == [{"k": "v1"}]
    # Ensure DropOrder model is importable and untouched
    assert DropOrder.__tablename__ == "tb_drop_orders"
