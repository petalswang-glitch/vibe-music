"""Unit and integration tests for pg_trgm unified search, suggest, hot, and 4D ranking."""

from datetime import UTC, date, datetime

import pytest_asyncio
from test_account import account as account
from test_account import bearer, login

from app.models import (
    Album,
    Artist,
    Favorite,
    Genre,
    PlayEvent,
    Playlist,
    Song,
    SongArtist,
    Style,
)
from app.services.recommend.profile import UserProfile
from app.services.search_ranker import (
    compute_text_score,
    escape_like,
    normalize_text,
    score_song_hit,
    tokenize_query,
)


def test_normalize_tokenize_and_escape():
    assert normalize_text("  Café   De  Lune ") == "cafe de lune"
    assert tokenize_query("Ed   Sheeran  Perfect  ed") == ["ed", "sheeran", "perfect"]
    assert escape_like("100%_test\\a") == "100\\%\\_test\\\\a"


def test_text_score_hierarchy_and_personal_never_overrides_exact():
    exact = compute_text_score("love", ["love"], title="Love", artist_names=["A"])
    prefix = compute_text_score("love", ["love"], title="Love Story", artist_names=["A"])
    sub = compute_text_score("love", ["love"], title="Crazy Little Love", artist_names=["A"])
    fuzzy = compute_text_score("lovve", ["lovve"], title="Love", artist_names=["A"], trgm_sim=0.6)
    assert exact > prefix > sub > fuzzy > 0

    # Even with max personal preference + max hot + audio, substring must NOT beat exact title
    profile = UserProfile(user_id=1, style_weights={1: 10.0}, artist_weights={2: 10.0})
    exact_key = score_song_hit(
        text_score=exact,
        sort="relevance",
        profile=profile,
        song_styles=set(),
        song_artists=set(),
        hot_count=0,
        max_hot=100,
        has_audio=False,
        release_time=date(2020, 1, 1),
        song_id=10,
    )
    boosted_sub_key = score_song_hit(
        text_score=sub,
        sort="relevance",
        profile=profile,
        song_styles={1},
        song_artists={2},
        hot_count=100,
        max_hot=100,
        has_audio=True,
        release_time=date(2025, 1, 1),
        song_id=1,
    )
    assert exact_key > boosted_sub_key

    # Within same text tier, personal preference raises favorite artist above neutral track
    fav_sub = score_song_hit(
        text_score=sub,
        sort="relevance",
        profile=profile,
        song_styles={1},
        song_artists={2},
        hot_count=0,
        max_hot=10,
        has_audio=False,
        release_time=date(2022, 1, 1),
        song_id=20,
    )
    neutral_sub = score_song_hit(
        text_score=sub,
        sort="relevance",
        profile=profile,
        song_styles=set(),
        song_artists=set(),
        hot_count=0,
        max_hot=10,
        has_audio=False,
        release_time=date(2022, 1, 1),
        song_id=5,
    )
    assert fav_sub > neutral_sub
    # In "pure" mode, smaller song_id tiebreaks (personal preference is ignored)
    assert score_song_hit(
        text_score=sub,
        sort="pure",
        profile=profile,
        song_styles=set(),
        song_artists=set(),
        hot_count=0,
        max_hot=10,
        has_audio=False,
        release_time=date(2022, 1, 1),
        song_id=5,
    ) > score_song_hit(
        text_score=sub,
        sort="pure",
        profile=profile,
        song_styles={1},
        song_artists={2},
        hot_count=10,
        max_hot=10,
        has_audio=True,
        release_time=date(2025, 1, 1),
        song_id=20,
    )


@pytest_asyncio.fixture
async def search_catalogue(account):
    session = account["session"]
    tag = account["tag"]
    ed = Artist(name=f"Ed Sheeran {tag}", area="UK")
    ariana = Artist(name=f"Ariana Grande {tag}", area="US")
    guest = Artist(name=f"Collab Guest {tag}", area="US")
    s_pop = Style(name=f"dream-pop-{tag}")
    s_rock = Style(name=f"indie-rock-{tag}")
    session.add_all([ed, ariana, guest, s_pop, s_rock])
    await session.flush()

    alb = Album(title=f"Divide {tag}", artist_id=ed.id, release_date=date(2017, 3, 3))
    session.add(alb)
    await session.flush()

    perfect = Song(
        artist_id=ed.id,
        album_id=alb.id,
        name="Perfect",
        album=f"Divide {tag}",
        release_time=date(2017, 3, 3),
        audio_key="songs/perfect.mp3",
    )
    night_ed = Song(
        artist_id=ed.id,
        name=f"Silent Night {tag}",
        album="Singles",
        release_time=date(2021, 5, 1),
    )
    night_ari = Song(
        artist_id=ariana.id,
        name=f"Moonlit Night {tag}",
        album="Positions",
        release_time=date(2024, 1, 1),
    )
    night_exact = Song(
        artist_id=guest.id,
        name=f"Night {tag}",
        album="Exact",
        release_time=date(2019, 1, 1),
    )
    session.add_all([perfect, night_ed, night_ari, night_exact])
    await session.flush()

    session.add(SongArtist(song_id=perfect.id, artist_id=guest.id, role="featured", position=1))
    session.add_all([
        Genre(song_id=perfect.id, style_id=s_pop.id),
        Genre(song_id=night_ed.id, style_id=s_rock.id),
        Genre(song_id=night_ari.id, style_id=s_pop.id),
    ])
    pub_pl = Playlist(
        title=f"Ed Sheeran Essentials {tag}",
        style=s_pop.name,
        visibility="public",
        is_official=True,
    )
    priv_pl = Playlist(
        title=f"Ed Sheeran Secret {tag}",
        owner_id=account["user"].id,
        visibility="private",
        is_official=False,
    )
    session.add_all([pub_pl, priv_pl])
    now = datetime.now(UTC)
    session.add_all([PlayEvent(user_id=None, song_id=perfect.id, created_at=now) for _ in range(5)])
    await session.flush()
    return {
        "ed": ed,
        "ariana": ariana,
        "guest": guest,
        "album": alb,
        "perfect": perfect,
        "night_ed": night_ed,
        "night_ari": night_ari,
        "night_exact": night_exact,
        "pub_pl": pub_pl,
        "priv_pl": priv_pl,
        "tag": tag,
    }


async def test_unified_search_multi_entity_multi_token_coartist_and_typo(
    account, search_catalogue
):
    client = account["client"]
    c = search_catalogue
    tag = c["tag"]

    # 1. Searching artist name returns artist + songs + album + public playlist (never private!)
    res = (await client.get("/v1/search", params={"q": f"Ed Sheeran {tag}"})).json()["data"]
    assert res["artists"]["items"][0]["artistId"] == c["ed"].id
    assert c["perfect"].id in {s["songId"] for s in res["songs"]["items"]}
    assert c["album"].id in {a["albumId"] for a in res["albums"]["items"]}
    pl_ids = {p["playlistId"] for p in res["playlists"]["items"]}
    assert c["pub_pl"].id in pl_ids and c["priv_pl"].id not in pl_ids

    # 2. Multi-token "Artist + Song" hits Perfect #1
    combo = (await client.get("/v1/search", params={"q": f"Ed Sheeran {tag} Perfect"})).json()[
        "data"
    ]
    assert combo["songs"]["items"][0]["songId"] == c["perfect"].id

    # 3. Co-artist search surfaces featured track
    collab = (
        await client.get("/v1/search", params={"q": f"Collab Guest {tag}", "type": "song"})
    ).json()["data"]
    assert c["perfect"].id in {s["songId"] for s in collab["songs"]["items"]}

    # 4. Typo tolerance via pg_trgm ("Ed Sheran <tag>" still finds Ed Sheeran & Perfect)
    typo = (await client.get("/v1/search", params={"q": f"Ed Sheran {tag}"})).json()["data"]
    assert c["ed"].id in {a["artistId"] for a in typo["artists"]["items"]}
    assert c["perfect"].id in {s["songId"] for s in typo["songs"]["items"]}

    # 5. Legacy POST /song/getAllSongs supports unified keyword
    legacy = (
        await client.post(
            "/song/getAllSongs",
            json={"pageNum": 1, "pageSize": 10, "keyword": f"Ed Sheeran {tag} Perfect"},
        )
    ).json()["data"]
    assert legacy["items"][0]["songId"] == c["perfect"].id


async def test_personalized_rerank_sort_modes_suggest_and_hot(account, search_catalogue):
    client = account["client"]
    c = search_catalogue
    tag = c["tag"]
    token = await login(account)

    # User favorites Ariana Grande's track -> prefers Ariana & dream-pop (not Ed / indie-rock)
    account["session"].add(
        Favorite(
            user_id=account["user"].id,
            type=0,
            song_id=c["night_ari"].id,
            create_time=datetime.now(UTC),
        )
    )
    await account["session"].flush()

    # Exact match "Night <tag>" ALWAYS ranks #1 even with personal boost on Ariana
    rel = (
        await client.get(
            "/v1/search",
            params={"q": f"Night {tag}", "type": "song", "sort": "relevance"},
            headers=bearer(token),
        )
    ).json()["data"]["songs"]["items"]
    assert rel[0]["songId"] == c["night_exact"].id
    # Between the two substring hits (night_ed vs night_ari), Ariana's track beats Ed's
    ids = [s["songId"] for s in rel]
    assert ids.index(c["night_ari"].id) < ids.index(c["night_ed"].id)

    # In "pure" sort mode, personal boost is disabled -> smaller song_id (night_ed) comes first
    pure = (
        await client.get(
            "/v1/search",
            params={"q": f"Night {tag}", "type": "song", "sort": "pure"},
            headers=bearer(token),
        )
    ).json()["data"]["songs"]["items"]
    pure_ids = [s["songId"] for s in pure]
    assert pure_ids[0] == c["night_exact"].id
    assert pure_ids.index(c["night_ed"].id) < pure_ids.index(c["night_ari"].id)

    # Suggest & Hot search endpoints
    sug = (await client.get("/v1/search/suggest", params={"q": f"Ed Sheeran {tag}"})).json()[
        "data"
    ]
    assert any(item["kind"] == "artist" and item["id"] == c["ed"].id for item in sug["items"])
    hot = (await client.get("/v1/search/hot")).json()["data"]["items"]
    assert len(hot) > 0
