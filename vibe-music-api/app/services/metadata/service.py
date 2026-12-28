"""Aggregate open metadata providers with caching, fallback, and SSRF-safe cover fetching."""

import asyncio
import hashlib
import ipaddress
import json
import logging
import re
from urllib.parse import urlparse

import httpx
from fastapi import HTTPException
from redis.exceptions import RedisError

from app.core.security import BusinessError
from app.services.metadata.itunes_provider import search_itunes
from app.services.metadata.lrclib_provider import search_lrclib

logger = logging.getLogger(__name__)
CACHE_TTL_SECONDS = 3600
MAX_REMOTE_COVER_BYTES = 5 * 1024 * 1024
ALLOWED_COVER_SUFFIXES = (".mzstatic.com", "coverartarchive.org")
USER_AGENT = "VibeMusic/0.1 (metadata-lookup)"


def _norm(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"[\W_]+", "", value.casefold())


def score_match(
    item: dict,
    *,
    title: str,
    artist: str | None,
    album: str | None,
    duration: float | None,
) -> int:
    score = 0
    q_title, i_title = _norm(title), _norm(item.get("title"))
    if q_title and i_title:
        if q_title == i_title:
            score += 50
        elif q_title in i_title or i_title in q_title:
            score += 30
    q_artist, i_artist = _norm(artist), _norm(item.get("artist"))
    if q_artist and i_artist:
        if q_artist == i_artist:
            score += 30
        elif q_artist in i_artist or i_artist in q_artist:
            score += 18
    q_album, i_album = _norm(album), _norm(item.get("album"))
    if q_album and i_album:
        if q_album == i_album:
            score += 15
        elif q_album in i_album or i_album in q_album:
            score += 8
    i_duration = item.get("durationSeconds")
    if duration and duration > 0 and isinstance(i_duration, (int, float)):
        diff = abs(duration - i_duration)
        if diff <= 2:
            score += 10
        elif diff <= 6:
            score += 5
    if item.get("coverUrl"):
        score += 4
    if item.get("releaseDate"):
        score += 2
    if item.get("hasSyncedLyrics"):
        score += 8
    return score


def validate_cover_url(url: str) -> str:
    parsed = urlparse(url.strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise BusinessError("仅支持安全的 HTTPS 封面地址")
    if parsed.username or parsed.password:
        raise BusinessError("封面地址格式无效")
    if parsed.port not in (None, 443):
        raise BusinessError("封面地址端口无效")
    host = parsed.hostname.lower().rstrip(".")
    try:
        ipaddress.ip_address(host)
        raise BusinessError("不允许使用 IP 地址作为封面来源")
    except ValueError:
        pass
    allowed = any(
        host == suffix.lstrip(".")
        or (suffix.startswith(".") and host.endswith(suffix))
        for suffix in ALLOWED_COVER_SUFFIXES
    )
    if not allowed:
        raise BusinessError("不支持的封面图片域名")
    return url.strip()


def cache_key(title: str, artist: str | None, album: str | None, duration: float | None) -> str:
    rounded = round(duration) if duration and duration > 0 else 0
    raw = json.dumps([_norm(title), _norm(artist), _norm(album), rounded])
    return f"meta:search:v1:{hashlib.sha256(raw.encode()).hexdigest()}"


def _pick_best_lyric(
    candidate: dict,
    lyrics: list[dict],
) -> dict | None:
    if not lyrics:
        return None
    best = max(
        lyrics,
        key=lambda lyric: score_match(
            lyric,
            title=candidate.get("title") or "",
            artist=candidate.get("artist"),
            album=candidate.get("album"),
            duration=candidate.get("durationSeconds"),
        ),
    )
    score = score_match(
        best,
        title=candidate.get("title") or "",
        artist=candidate.get("artist"),
        album=candidate.get("album"),
        duration=candidate.get("durationSeconds"),
    )
    # Attach only when title/artist match reasonably well.
    return best if score >= 50 else None


async def search_metadata(
    client: httpx.AsyncClient,
    redis,
    *,
    title: str,
    artist: str | None = None,
    album: str | None = None,
    duration: float | None = None,
) -> dict:
    clean_title = title.strip()
    if not clean_title:
        raise BusinessError("请输入歌名")
    key = cache_key(clean_title, artist, album, duration)
    if redis is not None:
        try:
            raw = await redis.get(key)
            if raw:
                cached = json.loads(raw)
                if isinstance(cached, dict):
                    return {**cached, "cached": True}
        except (RedisError, ValueError, TypeError):
            logger.warning("Metadata cache read failed; continuing without cache")

    warnings: list[str] = []
    itunes_res, lrc_res = await asyncio.gather(
        search_itunes(client, title=clean_title, artist=artist),
        search_lrclib(client, title=clean_title, artist=artist, album=album),
        return_exceptions=True,
    )
    items: list[dict] = []
    lyrics: list[dict] = []
    if isinstance(itunes_res, Exception):
        reason = type(itunes_res).__name__
        logger.warning("iTunes metadata search failed (%s: %s)", reason, itunes_res)
        warnings.append(f"封面/专辑源（iTunes）暂时不可用（{reason}）")
    else:
        items = itunes_res
    if isinstance(lrc_res, Exception):
        reason = type(lrc_res).__name__
        logger.warning("LRCLIB lyrics search failed (%s: %s)", reason, lrc_res)
        warnings.append(f"歌词源（LRCLIB）暂时不可用（{reason}）")
    else:
        lyrics = sorted(
            lrc_res,
            key=lambda row: (
                score_match(row, title=clean_title, artist=artist, album=album, duration=duration),
                int(bool(row.get("hasSyncedLyrics"))),
            ),
            reverse=True,
        )

    enriched = []
    for item in items:
        lyric_match = _pick_best_lyric(item, lyrics)
        score = score_match(item, title=clean_title, artist=artist, album=album, duration=duration)
        if lyric_match and lyric_match.get("hasSyncedLyrics"):
            score += 8
        enriched.append(
            {
                **item,
                "hasSyncedLyrics": bool(lyric_match and lyric_match.get("hasSyncedLyrics")),
                "lyric": lyric_match.get("lyric") if lyric_match else None,
                "score": score,
            }
        )
    enriched.sort(key=lambda row: row["score"], reverse=True)
    result = {"items": enriched, "lyrics": lyrics, "warnings": warnings, "cached": False}
    if redis is not None and not warnings and (enriched or lyrics):
        try:
            await redis.set(key, json.dumps(result), ex=CACHE_TTL_SECONDS)
        except RedisError:
            logger.warning("Metadata cache write failed")
    return result


async def download_cover_bytes(client: httpx.AsyncClient, raw_url: str) -> bytes:
    url = validate_cover_url(raw_url)
    try:
        async with client.stream(
            "GET",
            url,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=False,
            timeout=10.0,
        ) as response:
            if response.status_code != 200:
                raise HTTPException(502, "封面图片下载失败")
            content_type = response.headers.get("content-type", "").split(";", 1)[0].strip()
            if not content_type.startswith("image/"):
                raise BusinessError("目标地址不是有效的图片资源")
            data = bytearray()
            async for chunk in response.aiter_bytes(64 * 1024):
                data.extend(chunk)
                if len(data) > MAX_REMOTE_COVER_BYTES:
                    raise HTTPException(413, "远程封面图片不能超过5MB")
            return bytes(data)
    except httpx.RequestError:
        raise HTTPException(502, "封面图片服务暂时不可用") from None
