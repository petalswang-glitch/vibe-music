"""iTunes Search API adapter (no API key required)."""

import re

import httpx

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
USER_AGENT = "VibeMusic/0.1 (metadata-lookup)"


def upgrade_artwork_url(url: str | None) -> str | None:
    if not url or not url.startswith("https://"):
        return None
    # Request a crisp 600x600 cover instead of the default 100x100 thumbnail.
    return re.sub(r"/\d+x\d+bb\.(jpg|jpeg|png|webp)$", r"/600x600bb.\1", url)


def normalize_date(raw: str | None) -> str | None:
    if not raw or len(raw) < 10:
        return None
    candidate = raw[:10]
    return candidate if re.fullmatch(r"\d{4}-\d{2}-\d{2}", candidate) else None


async def search_itunes(
    client: httpx.AsyncClient,
    *,
    title: str,
    artist: str | None = None,
    limit: int = 8,
) -> list[dict]:
    term = " ".join(part for part in (title.strip(), (artist or "").strip()) if part)
    if not term:
        return []
    response = await client.get(
        ITUNES_SEARCH_URL,
        params={"term": term, "entity": "song", "limit": min(max(limit, 1), 15)},
        headers={"User-Agent": USER_AGENT},
        timeout=12.0,
    )
    response.raise_for_status()
    payload = response.json()
    results = []
    for item in payload.get("results") or []:
        track_name = (item.get("trackName") or "").strip()
        artist_name = (item.get("artistName") or "").strip()
        if not track_name:
            continue
        duration_ms = item.get("trackTimeMillis")
        duration = (
            round(duration_ms / 1000, 2)
            if isinstance(duration_ms, (int, float)) and duration_ms > 0
            else None
        )
        results.append(
            {
                "source": "itunes",
                "title": track_name,
                "artist": artist_name or None,
                "album": (item.get("collectionName") or "").strip() or None,
                "releaseDate": normalize_date(item.get("releaseDate")),
                "durationSeconds": duration,
                "coverUrl": upgrade_artwork_url(item.get("artworkUrl100")),
                "genre": (item.get("primaryGenreName") or "").strip() or None,
            }
        )
    return results
