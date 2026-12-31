"""Redis advanced data structures: Bitmap check-in, HyperLogLog UV, and real-time ZSet charts."""

import logging
from datetime import UTC, date, datetime, timedelta

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

SIGN_TTL_SECONDS = 90 * 24 * 3600
UV_TTL_SECONDS = 48 * 3600
CHART_DAILY_TTL_SECONDS = 35 * 24 * 3600
CHART_AGG_TTL_SECONDS = 30


def _today_utc(today: date | None = None) -> date:
    return today or datetime.now(UTC).date()


def sign_key(user_id: int, day: date) -> str:
    return f"sign:v1:{user_id}:{day.strftime('%Y%m')}"


def uv_key(entity: str, entity_id: int, day: date) -> str:
    return f"uv:{entity}:v1:{entity_id}:{day.strftime('%Y%m%d')}"


def chart_daily_key(day: date) -> str:
    return f"chart:daily:v1:{day.strftime('%Y%m%d')}"


def count_trailing_ones(bits: int, max_days: int) -> int:
    """Count consecutive signed days ending at the least significant bit."""
    streak = 0
    val = max(0, int(bits))
    for _ in range(max_days):
        if (val & 1) == 0:
            break
        streak += 1
        val >>= 1
    return streak


async def _read_month_bits(redis: Redis, key: str, day_of_month: int) -> int:
    # BITFIELD key GET u{day_of_month} 0 extracts bits [0 .. day_of_month-1] as unsigned int
    raw = await redis.execute_command("BITFIELD", key, "GET", f"u{day_of_month}", "0")
    if isinstance(raw, (list, tuple)) and raw and raw[0] is not None:
        return int(raw[0])
    return 0


async def checkin_today(
    redis: Redis | None,
    user_id: int,
    *,
    today: date | None = None,
) -> dict[str, object]:
    day = _today_utc(today)
    month_str = day.strftime("%Y-%m")
    if redis is None:
        return {
            "signedToday": True,
            "alreadySigned": False,
            "streakDays": 1,
            "monthTotal": 1,
            "month": month_str,
        }
    key = sign_key(user_id, day)
    offset = day.day - 1
    previous = await redis.setbit(key, offset, 1)
    await redis.expire(key, SIGN_TTL_SECONDS)
    bits = await _read_month_bits(redis, key, day.day)
    total = int(await redis.bitcount(key))
    return {
        "signedToday": True,
        "alreadySigned": bool(previous),
        "streakDays": count_trailing_ones(bits, day.day),
        "monthTotal": total,
        "month": month_str,
    }


async def get_checkin_stats(
    redis: Redis | None,
    user_id: int,
    *,
    today: date | None = None,
) -> dict[str, object]:
    day = _today_utc(today)
    month_str = day.strftime("%Y-%m")
    if redis is None:
        return {"signedToday": False, "streakDays": 0, "monthTotal": 0, "month": month_str}
    key = sign_key(user_id, day)
    try:
        signed_today = bool(await redis.getbit(key, day.day - 1))
        bits = await _read_month_bits(redis, key, day.day)
        total = int(await redis.bitcount(key))
    except RedisError:
        logger.warning("Checkin stats read failed; returning defaults")
        return {"signedToday": False, "streakDays": 0, "monthTotal": 0, "month": month_str}
    # If not signed today, show streak up through yesterday so user sees ongoing streak.
    streak = (
        count_trailing_ones(bits, day.day)
        if signed_today
        else count_trailing_ones(bits >> 1, max(0, day.day - 1))
    )
    return {
        "signedToday": signed_today,
        "streakDays": streak,
        "monthTotal": total,
        "month": month_str,
    }


async def record_uv(
    redis: Redis | None,
    entity: str,
    entity_id: int,
    viewer: str,
    *,
    today: date | None = None,
) -> int:
    if redis is None or not viewer:
        return 0
    key = uv_key(entity, entity_id, _today_utc(today))
    try:
        await redis.pfadd(key, viewer)
        await redis.expire(key, UV_TTL_SECONDS)
        return int(await redis.pfcount(key))
    except RedisError:
        logger.warning("HyperLogLog UV update failed for %s:%s", entity, entity_id)
        return 0


async def get_uv(
    redis: Redis | None,
    entity: str,
    entity_id: int,
    *,
    today: date | None = None,
) -> int:
    if redis is None:
        return 0
    key = uv_key(entity, entity_id, _today_utc(today))
    try:
        return int(await redis.pfcount(key))
    except RedisError:
        return 0


async def record_chart_play(
    redis: Redis | None,
    song_id: int,
    *,
    today: date | None = None,
) -> None:
    if redis is None:
        return
    day = _today_utc(today)
    key = chart_daily_key(day)
    try:
        await redis.zincrby(key, 1, str(song_id))
        await redis.expire(key, CHART_DAILY_TTL_SECONDS)
    except RedisError:
        logger.warning("Real-time ZSet chart update failed for song %s", song_id)


async def top_song_ids_from_zset(
    redis: Redis | None,
    *,
    days: int = 7,
    limit: int = 20,
    today: date | None = None,
) -> list[tuple[int, int]]:
    """Aggregate last N daily ZSets via ZUNIONSTORE and return top (song_id, score) pairs."""
    if redis is None or days <= 0 or limit <= 0:
        return []
    ref = _today_utc(today)
    keys = [chart_daily_key(ref - timedelta(days=offset)) for offset in range(days)]
    agg_key = f"chart:agg:v1:{days}d:{ref.strftime('%Y%m%d')}"
    try:
        await redis.zunionstore(agg_key, keys)
        await redis.expire(agg_key, CHART_AGG_TTL_SECONDS)
        raw = await redis.zrevrange(agg_key, 0, limit - 1, withscores=True)
    except RedisError:
        logger.warning("Real-time ZSet chart read failed; falling back to PostgreSQL")
        return []
    out: list[tuple[int, int]] = []
    for member, score in raw or ():
        try:
            sid = int(member.decode("utf-8") if isinstance(member, bytes) else member)
            cnt = int(score)
            if sid > 0 and cnt > 0:
                out.append((sid, cnt))
        except (ValueError, TypeError):
            continue
    return out
