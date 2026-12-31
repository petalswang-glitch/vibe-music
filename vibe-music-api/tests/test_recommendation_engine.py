"""Unit and integration tests for the 4-layer recommendation engine."""

from datetime import UTC, date, datetime, timedelta
from unittest.mock import AsyncMock

from redis.exceptions import ConnectionError
from test_account import account as account

from app.models import Artist, Favorite, Genre, PlayEvent, Playlist, PlaylistBinding, Song, Style
from app.services import recommendation as service
from app.services.recommend.profile import UserProfile, time_decay
from app.services.recommend.ranker import diversify_and_select, score_candidates
from app.services.recommend.recall import (
    _valid_id_list,
    get_exposed_ids,
    pool_key,
    record_exposed_ids,
)


def test_time_decay_half_life_and_bounds():
    now = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    assert time_decay(now, now) == 1.0
    assert abs(time_decay(now - timedelta(days=21), now) - 0.5) < 1e-6
    assert abs(time_decay(now - timedelta(days=42), now) - 0.25) < 1e-6
    assert time_decay(None, now) == 1.0
    assert time_decay(now + timedelta(days=1), now) == 1.0


def test_score_candidates_weights_and_penalties():
    profile = UserProfile(
        user_id=1,
        recent_played_24h={2},
        style_weights={10: 10.0, 20: 2.0},
        artist_weights={100: 10.0},
    )
    today = date(2026, 6, 1)
    rows = [
        {"song_id": 1, "artist_id": 100, "release_time": today, "has_audio": True},
        {"song_id": 2, "artist_id": 100, "release_time": today, "has_audio": True},
        {"song_id": 3, "artist_id": 100, "release_time": today, "has_audio": True},
        {"song_id": 4, "artist_id": 200, "release_time": today, "has_audio": False},
    ]
    personal, exploration = score_candidates(
        rows,
        profile=profile,
        song_styles={1: {10}, 2: {10}, 3: {10}, 4: {99}},
        song_artists={1: {100}, 2: {100}, 3: {100}, 4: {200}},
        hot_counts={4: 50},
        exposed_ids={3},
        today=today,
    )
    # Song 1 (fresh match) > Song 3 (exposed -0.20) > Song 2 (recent24h -0.25)
    assert [c.song_id for c in personal] == [1, 3, 2]
    # Song 4 matches neither style nor artist -> routed to exploration pool
    assert [c.song_id for c in exploration] == [4]


def test_diversify_enforces_artist_cap_no_back_to_back_and_exploration():
    profile = UserProfile(user_id=1, style_weights={1: 10.0}, artist_weights={})
    today = date(2026, 6, 1)
    # 12 personalized songs: 6 by artist 1, 3 by artist 2, 3 by artist 3; plus 4 exploration songs
    rows = [
        {"song_id": i, "artist_id": 1, "release_time": today, "has_audio": True}
        for i in range(1, 7)
    ] + [
        {"song_id": i, "artist_id": 2, "release_time": today, "has_audio": True}
        for i in range(7, 10)
    ] + [
        {"song_id": i, "artist_id": 3, "release_time": today, "has_audio": True}
        for i in range(10, 13)
    ] + [
        {"song_id": i, "artist_id": 4 + i, "release_time": today, "has_audio": True}
        for i in range(13, 17)
    ]
    song_styles = {i: {1} for i in range(1, 13)} | {i: {2} for i in range(13, 17)}
    personal, exploration = score_candidates(
        rows,
        profile=profile,
        song_styles=song_styles,
        song_artists={},
        hot_counts={},
        exposed_ids=set(),
        today=today,
    )
    picked = diversify_and_select(
        personal, exploration, limit=9, max_per_artist=2, explore_slots=2
    )
    assert len(picked) == 9
    # Artist 1 had 6 tracks in personal pool; pass 1 caps each artist at 2 (2*3 + 2 explore = 8),
    # pass 2 fills 1 extra track without back-to-back repetition.
    artist_seq = [r["artist_id"] for r in picked]
    for prev, curr in zip(artist_seq, artist_seq[1:], strict=False):
        assert prev != curr
    explore_ids = {13, 14, 15, 16}
    picked_ids = [r["song_id"] for r in picked]
    assert len(set(picked_ids) & explore_ids) == 2
    # Exploration tracks never displace top 5 personalized picks
    assert not (set(picked_ids[:5]) & explore_ids)


async def test_profile_fingerprint_and_exposure_helpers():
    p1 = UserProfile(user_id=7, favorite_song_ids={1, 2}, style_weights={3: 5.04})
    p2 = UserProfile(user_id=7, favorite_song_ids={2, 1}, style_weights={3: 5.02})
    p3 = UserProfile(user_id=7, favorite_song_ids={1, 2, 9}, style_weights={3: 5.04})
    assert p1.fingerprint() == p2.fingerprint()
    assert p1.fingerprint() != p3.fingerprint()
    assert pool_key(7, p1.fingerprint()).startswith("recommend:songs:v2:7:")
    assert _valid_id_list([1, 2, 3], max_len=5) == [1, 2, 3]
    assert _valid_id_list([], max_len=5) is None
    assert _valid_id_list([1, 1], max_len=5) is None
    assert _valid_id_list([True], max_len=5) is None

    mock_redis = AsyncMock()
    mock_redis.zrangebyscore.return_value = [b"11", "22", "bad", "-3"]
    assert await get_exposed_ids(mock_redis, 7, now_ts=1000.0) == {11, 22}
    await record_exposed_ids(mock_redis, 7, [11, 22], now_ts=1000.0)
    mock_redis.zadd.assert_awaited_once()
    mock_redis.expire.assert_awaited_once()

    broken = AsyncMock()
    broken.zrangebyscore.side_effect = ConnectionError("offline")
    broken.zremrangebyscore.side_effect = ConnectionError("offline")
    assert await get_exposed_ids(broken, 7, now_ts=1000.0) == set()
    await record_exposed_ids(broken, 7, [11], now_ts=1000.0)


async def test_time_decay_and_playlist_signal_outweigh_stale_favorite(account):
    session = account["session"]
    tag = account["tag"]
    old_style = Style(name=f"old-{tag}")
    new_style = Style(name=f"new-{tag}")
    artists = [Artist(name=f"Artist-{i}-{tag}") for i in range(10)]
    session.add_all([old_style, new_style, *artists])
    await session.flush()

    old_songs = [
        Song(
            artist_id=artists[i % 5].id,
            name=f"Old {i}",
            album="Old Album",
            release_time=date(2024, 1, 1),
        )
        for i in range(6)
    ]
    new_songs = [
        Song(
            artist_id=artists[5 + i % 5].id,
            name=f"New {i}",
            album="New Album",
            release_time=date(2024, 1, 1),
        )
        for i in range(6)
    ]
    session.add_all([*old_songs, *new_songs])
    await session.flush()
    session.add_all(
        [Genre(song_id=s.id, style_id=old_style.id) for s in old_songs]
        + [Genre(song_id=s.id, style_id=new_style.id) for s in new_songs]
    )
    # 90-day-old favorite on old_style vs. brand-new user playlist track + play on new_style
    now = datetime.now(UTC)
    session.add(
        Favorite(
            user_id=account["user"].id,
            type=0,
            song_id=old_songs[0].id,
            create_time=now - timedelta(days=90),
        )
    )
    own_pl = Playlist(
        title=f"My Mix {tag}",
        owner_id=account["user"].id,
        visibility="private",
        is_official=False,
        update_time=now,
    )
    session.add(own_pl)
    await session.flush()
    session.add(PlaylistBinding(playlist_id=own_pl.id, song_id=new_songs[0].id, position=0))
    session.add(PlayEvent(user_id=account["user"].id, song_id=new_songs[0].id, created_at=now))
    await session.flush()

    recs = await service.songs(session, account["user"].id, None)
    top5_ids = {r["song_id"] for r in recs[:5]}
    assert top5_ids == {s.id for s in new_songs[1:]}
    # Private user playlists must never leak into playlist recommendations
    pl_recs = await service.playlists(session, account["user"].id)
    assert own_pl.id not in {p["playlist_id"] for p in pl_recs}


async def test_artist_recall_surfaces_same_artist_across_genres_and_guest_hot_ranking(account):
    session = account["session"]
    tag = account["tag"]
    s_rock = Style(name=f"rock-{tag}")
    s_jazz = Style(name=f"jazz-{tag}")
    fav_artist = Artist(name=f"FavArtist-{tag}")
    other_artist = Artist(name=f"OtherArtist-{tag}")
    session.add_all([s_rock, s_jazz, fav_artist, other_artist])
    await session.flush()

    seed = Song(
        artist_id=fav_artist.id, name="Seed Rock", album="Rock", release_time=date(2025, 1, 1)
    )
    cross_genre = Song(
        artist_id=fav_artist.id,
        name="Same Artist Jazz",
        album="Jazz",
        release_time=date(2025, 1, 2),
    )
    hot_track = Song(
        artist_id=other_artist.id, name="Viral Hit", album="Hits", release_time=date(2025, 1, 1)
    )
    cold_tracks = [
        Song(
            artist_id=other_artist.id,
            name=f"Cold {i}",
            album="Archive",
            release_time=date(2020, 1, 1),
        )
        for i in range(10)
    ]
    session.add_all([seed, cross_genre, hot_track, *cold_tracks])
    await session.flush()
    session.add_all([
        Genre(song_id=seed.id, style_id=s_rock.id),
        Genre(song_id=cross_genre.id, style_id=s_jazz.id),
        Genre(song_id=hot_track.id, style_id=s_jazz.id),
    ])
    now = datetime.now(UTC)
    session.add(
        Favorite(user_id=account["user"].id, type=0, song_id=seed.id, create_time=now)
    )
    session.add_all(
        [PlayEvent(user_id=None, song_id=hot_track.id, created_at=now) for _ in range(15)]
    )
    await session.flush()

    # Logged-in user gets same artist's cross-genre song ranked #1 via artist recall
    user_recs = await service.songs(session, account["user"].id, None)
    assert user_recs[0]["song_id"] == cross_genre.id
    # Cold-start guest gets the 30-day hot track ranked #1
    guest_recs = await service.songs(session, None, None)
    assert guest_recs[0]["song_id"] == hot_track.id


async def test_exposure_dedup_rotates_consecutive_refreshes(account):
    session, redis = account["session"], account["redis"]
    tag = account["tag"]
    style = Style(name=f"pop-{tag}")
    artists = [Artist(name=f"PopArtist-{i}-{tag}") for i in range(25)]
    session.add_all([style, *artists])
    await session.flush()
    songs = [
        Song(
            artist_id=artists[i % 25].id,
            name=f"Pop {i}",
            album="Pop Album",
            release_time=date(2025, 1, 1),
        )
        for i in range(45)
    ]
    session.add_all(songs)
    await session.flush()
    session.add_all([Genre(song_id=s.id, style_id=style.id) for s in songs])
    session.add(
        Favorite(
            user_id=account["user"].id,
            type=0,
            song_id=songs[0].id,
            create_time=datetime.now(UTC),
        )
    )
    await session.flush()

    first_ids = {r["song_id"] for r in await service.songs(session, account["user"].id, redis)}
    second_ids = {r["song_id"] for r in await service.songs(session, account["user"].id, redis)}
    assert len(first_ids) == 20 and len(second_ids) == 20
    # Second refresh should rotate to mostly unseen candidates due to Redis exposure penalty
    assert len(second_ids - first_ids) >= 15
