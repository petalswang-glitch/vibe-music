"""LRCLIB open lyrics adapter (no API key required)."""

import httpx

LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
USER_AGENT = "VibeMusic/0.1 (metadata-lookup)"


async def search_lrclib(
    client: httpx.AsyncClient,
    *,
    title: str,
    artist: str | None = None,
    album: str | None = None,
    limit: int = 8,
) -> list[dict]:
    track_name = title.strip()
    if not track_name:
        return []
    params: dict[str, str] = {"track_name": track_name}
    if artist and artist.strip():
        params["artist_name"] = artist.strip()
    if album and album.strip():
        params["album_name"] = album.strip()
    response = await client.get(
        LRCLIB_SEARCH_URL,
        params=params,
        headers={"User-Agent": USER_AGENT},
        timeout=12.0,
    )
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        return []
    results = []
    for item in rows[: min(max(limit, 1), 15)]:
        if not isinstance(item, dict):
            continue
        synced = (item.get("syncedLyrics") or "").strip() or None
        plain = (item.get("plainLyrics") or "").strip() or None
        if not synced and not plain:
            continue
        duration = item.get("duration")
        results.append(
            {
                "source": "lrclib",
                "title": (item.get("trackName") or item.get("name") or "").strip(),
                "artist": (item.get("artistName") or "").strip() or None,
                "album": (item.get("albumName") or "").strip() or None,
                "durationSeconds": (
                    round(float(duration), 2)
                    if isinstance(duration, (int, float)) and duration > 0
                    else None
                ),
                "hasSyncedLyrics": synced is not None,
                "lyric": synced or plain,
            }
        )
    return results
