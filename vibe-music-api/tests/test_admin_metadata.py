import httpx
import pytest
from test_account import account as account
from test_account import bearer
from test_admin import admin as admin
from test_admin import login
from test_favorite import catalogue as catalogue
from test_profile import avatar_png

from app.core.security import BusinessError
from app.models import Song
from app.services.metadata.itunes_provider import normalize_date, upgrade_artwork_url
from app.services.metadata.service import search_metadata, validate_cover_url


def test_itunes_helpers_upgrade_artwork_and_normalize_date():
    assert (
        upgrade_artwork_url("https://is1-ssl.mzstatic.com/image/thumb/a/100x100bb.jpg")
        == "https://is1-ssl.mzstatic.com/image/thumb/a/600x600bb.jpg"
    )
    assert upgrade_artwork_url("http://is1-ssl.mzstatic.com/100x100bb.jpg") is None
    assert normalize_date("2020-10-30T07:00:00Z") == "2020-10-30"
    assert normalize_date("invalid") is None


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://is1-ssl.mzstatic.com/a.jpg",
        "https://127.0.0.1/a.jpg",
        "https://169.254.169.254/latest/meta-data/",
        "https://is1-ssl.mzstatic.com.evil.com/a.jpg",
        "https://example.com/a.jpg",
        "https://user:pass@is1-ssl.mzstatic.com/a.jpg",
        "https://is1-ssl.mzstatic.com:8443/a.jpg",
    ],
)
def test_validate_cover_url_blocks_ssrf_and_untrusted_hosts(bad_url):
    with pytest.raises(BusinessError):
        validate_cover_url(bad_url)


def test_validate_cover_url_allows_trusted_https_hosts():
    assert validate_cover_url("https://is1-ssl.mzstatic.com/image/600x600bb.jpg").startswith(
        "https://is1-ssl.mzstatic.com/"
    )
    assert validate_cover_url("https://coverartarchive.org/release/abc/front").startswith(
        "https://coverartarchive.org/"
    )


async def test_search_metadata_aggregates_matches_and_degrades_gracefully():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "itunes.apple.com":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackName": "six thirty",
                            "artistName": "Ariana Grande",
                            "collectionName": "Positions",
                            "releaseDate": "2020-10-30T07:00:00Z",
                            "trackTimeMillis": 183000,
                            "artworkUrl100": "https://is1-ssl.mzstatic.com/thumb/100x100bb.jpg",
                            "primaryGenreName": "Pop",
                        }
                    ]
                },
            )
        if request.url.host == "lrclib.net":
            return httpx.Response(
                200,
                json=[
                    {
                        "trackName": "six thirty",
                        "artistName": "Ariana Grande",
                        "albumName": "Positions",
                        "duration": 183,
                        "syncedLyrics": "[00:01.00]Hello world",
                    }
                ],
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        data = await search_metadata(client, None, title="six thirty", artist="Ariana Grande")
    assert data["warnings"] == []
    assert len(data["items"]) == 1
    item = data["items"][0]
    assert item["coverUrl"] == "https://is1-ssl.mzstatic.com/thumb/600x600bb.jpg"
    assert item["releaseDate"] == "2020-10-30"
    assert item["hasSyncedLyrics"] is True
    assert item["lyric"] == "[00:01.00]Hello world"

    # Simulate lyrics provider outage: metadata items must still succeed.
    def degraded_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "lrclib.net":
            return httpx.Response(503)
        return handler(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(degraded_handler)) as client:
        degraded = await search_metadata(client, None, title="six thirty", artist="Ariana Grande")
    assert len(degraded["items"]) == 1
    assert degraded["items"][0]["lyric"] is None
    assert len(degraded["warnings"]) == 1


async def test_apply_cover_url_and_missing_filter(account, admin, catalogue):
    headers = bearer(await login(account, admin))
    client = account["client"]
    session = account["session"]
    song_id = catalogue["songs"][0].id

    # Missing authentication must fail.
    assert (
        await client.get("/admin/metadata/search", params={"title": "demo"})
    ).status_code == 401

    png = avatar_png()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=png, headers={"content-type": "image/png"})

    original_http = account["app"].state.metadata_http
    account["app"].state.metadata_http = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False
    )
    try:
        applied = await client.post(
            f"/admin/songs/{song_id}/applyCoverUrl",
            headers=headers,
            json={"coverUrl": "https://is1-ssl.mzstatic.com/image/600x600bb.jpg"},
        )
        assert applied.json()["code"] == 0
    finally:
        await account["app"].state.metadata_http.aclose()
        account["app"].state.metadata_http = original_http

    await session.refresh(catalogue["songs"][0])
    assert catalogue["songs"][0].cover_url.startswith(f"/media/songCovers/{song_id}/")

    # Verify missing filters work cleanly.
    res = await client.post(
        "/admin/getAllSongsByArtist",
        headers=headers,
        json={"pageNum": 1, "pageSize": 20, "missing": "cover"},
    )
    items = res.json()["data"]["items"] or []
    assert all(item["songId"] != song_id for item in items)

    lrc_res = await client.post(
        "/admin/getAllSongsByArtist",
        headers=headers,
        json={"pageNum": 1, "pageSize": 20, "missing": "lyric"},
    )
    assert lrc_res.json()["data"]["total"] >= 1
    assert await session.get(Song, song_id) is not None
