"""Unit and integration tests for Bitmap check-in, HyperLogLog UV, and real-time ZSet charts."""

from datetime import UTC, date, datetime

from test_account import account as account
from test_account import bearer, login
from test_recommendation import library as library

from app.services.redis_features import (
    chart_daily_key,
    checkin_today,
    count_trailing_ones,
    get_checkin_stats,
    record_chart_play,
    record_uv,
    top_song_ids_from_zset,
)


def test_count_trailing_ones_bit_math():
    assert count_trailing_ones(0b0, 10) == 0
    assert count_trailing_ones(0b1, 10) == 1
    assert count_trailing_ones(0b10111, 10) == 3
    assert count_trailing_ones(0b11110, 10) == 0


async def test_bitmap_checkin_streak_hll_uv_and_zset_charts(account, library):
    songs, _ = library
    client, redis = account["client"], account["redis"]
    uid = account["user"].id
    token = await login(account)

    # 1. Bitmap consecutive check-in streak (3 days in a row after a gap)
    d1, d3, d4, d5 = date(2026, 5, 1), date(2026, 5, 3), date(2026, 5, 4), date(2026, 5, 5)
    await checkin_today(redis, uid, today=d1)
    await checkin_today(redis, uid, today=d3)
    await checkin_today(redis, uid, today=d4)
    before = await get_checkin_stats(redis, uid, today=d5)
    assert before["signedToday"] is False
    assert before["streakDays"] == 2 and before["monthTotal"] == 3

    after = await checkin_today(redis, uid, today=d5)
    assert after["signedToday"] is True and after["alreadySigned"] is False
    assert after["streakDays"] == 3 and after["monthTotal"] == 4
    repeat = await checkin_today(redis, uid, today=d5)
    assert repeat["alreadySigned"] is True and repeat["streakDays"] == 3

    # HTTP check-in endpoint works cleanly
    http_res = (await client.post("/v1/checkin", headers=bearer(token))).json()
    assert http_res["code"] == 0 and http_res["data"]["signedToday"] is True
    stats_res = (await client.get("/v1/checkin/stats", headers=bearer(token))).json()["data"]
    assert stats_res["signedToday"] is True and stats_res["streakDays"] >= 1

    # 2. HyperLogLog UV deduplicates repeated visitors
    sid = songs[0].id
    for viewer in ("u:1", "u:1", "u:2", "ip:10.0.0.1", "ip:10.0.0.1"):
        await record_uv(redis, "song", sid, viewer)
    uv_res = (await client.get(f"/v1/uv/song/{sid}")).json()["data"]
    assert uv_res["dailyUv"] == 3

    # 3. Real-time ZSet charts aggregate multiple days and power /v1/songs/charts
    await redis.delete(chart_daily_key(datetime.now(UTC).date()), "cache:charts:v1:7d:20")
    for _ in range(3):
        await record_chart_play(redis, songs[2].id)
    await record_chart_play(redis, songs[1].id)
    pairs = await top_song_ids_from_zset(redis, days=7, limit=5)
    assert pairs[0] == (songs[2].id, 3) and pairs[1] == (songs[1].id, 1)

    chart_res = (await client.get("/v1/songs/charts", params={"window": "7d"})).json()["data"]
    assert chart_res["items"][0]["songId"] == songs[2].id
    assert chart_res["items"][0]["playCount"] == 3
