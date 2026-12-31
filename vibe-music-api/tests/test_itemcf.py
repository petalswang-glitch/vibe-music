"""Unit and integration tests for ItemCF similarity worker and collaborative recall."""

from datetime import UTC, date, datetime

from sqlalchemy import delete, select
from test_account import account as account
from test_favorite import other_identity

from app.models import (
    Artist,
    Favorite,
    Genre,
    Playlist,
    PlaylistBinding,
    Song,
    SongSimilarity,
    Style,
)
from app.services import recommendation as service
from app.worker.song_similarity import compute_item_similarities, rebuild_song_similarities


def test_compute_item_similarities_iuf_symmetry_and_topk():
    baskets = [
        ({1, 2}, 1.0),  # tight 2-song basket -> high IUF
        ({1, 2}, 1.0),
        ({1, 3, 4, 5, 6, 7, 8, 9, 10}, 1.0),  # large noisy basket -> damped by IUF
    ]
    rows = compute_item_similarities(baskets, top_k=2, min_co_count=1)
    by_pair = {(a, b): (score, cnt) for a, b, score, cnt in rows}
    # Symmetry and no self-pairs
    assert (1, 1) not in by_pair
    assert by_pair[(1, 2)] == by_pair[(2, 1)]
    # Top-K limit respected for song 1
    neighbors_of_1 = [b for a, b, _, _ in rows if a == 1]
    assert len(neighbors_of_1) == 2 and neighbors_of_1[0] == 2
    # Tight pair (1, 2) strictly outscores noisy pair (1, 3)
    assert by_pair[(1, 2)][0] > by_pair[(1, 3)][0]
    assert by_pair[(1, 2)][1] == 2

    # min_co_count=2 filters out single-occurrence pairs
    filtered = compute_item_similarities(baskets, top_k=10, min_co_count=2)
    assert {(a, b) for a, b, _, _ in filtered} == {(1, 2), (2, 1)}


async def test_itemcf_worker_and_cross_genre_recommendation(account):
    session = account["session"]
    tag = account["tag"]
    s_rock = Style(name=f"cf-rock-{tag}")
    s_ambient = Style(name=f"cf-ambient-{tag}")
    s_other = Style(name=f"cf-other-{tag}")
    a_rock = Artist(name=f"CF Rock Artist {tag}")
    a_ambient = Artist(name=f"CF Ambient Artist {tag}")
    a_noise = Artist(name=f"CF Noise Artist {tag}")
    session.add_all([s_rock, s_ambient, s_other, a_rock, a_ambient, a_noise])
    await session.flush()

    seed = Song(artist_id=a_rock.id, name="Seed Rock", album="A", release_time=date(2024, 1, 1))
    cf_hit = Song(
        artist_id=a_ambient.id, name="Cross-Genre Hit", album="B", release_time=date(2024, 1, 1)
    )
    distractors = [
        Song(artist_id=a_noise.id, name=f"Noise {i}", album="C", release_time=date(2025, 1, 1))
        for i in range(10)
    ]
    session.add_all([seed, cf_hit, *distractors])
    await session.flush()

    session.add_all([
        Genre(song_id=seed.id, style_id=s_rock.id),
        Genre(song_id=cf_hit.id, style_id=s_ambient.id),
        *[Genre(song_id=s.id, style_id=s_other.id) for s in distractors],
    ])

    # Co-occurrence signals: another user favorites both + curated playlist pairs them
    other, _ = await other_identity(account)
    now = datetime.now(UTC)
    session.add_all([
        Favorite(user_id=other.id, type=0, song_id=seed.id, create_time=now),
        Favorite(user_id=other.id, type=0, song_id=cf_hit.id, create_time=now),
    ])
    pl = Playlist(title=f"Curated Pair {tag}", visibility="public", is_official=True)
    session.add(pl)
    await session.flush()
    session.add_all([
        PlaylistBinding(playlist_id=pl.id, song_id=seed.id, position=0),
        PlaylistBinding(playlist_id=pl.id, song_id=cf_hit.id, position=1),
    ])
    await session.flush()

    stats = await rebuild_song_similarities(session, top_k=10, min_co_count=1)
    assert stats["pairs_written"] >= 2
    sim_row = await session.get(SongSimilarity, (seed.id, cf_hit.id))
    assert sim_row is not None and 0 < sim_row.score <= 1.0 and sim_row.co_count >= 2

    # Idempotent rebuild should succeed cleanly
    stats_again = await rebuild_song_similarities(session, top_k=10, min_co_count=1)
    assert stats_again["pairs_written"] == stats["pairs_written"]

    # Active user ONLY likes seed (Rock / a_rock); ItemCF surfaces cross-genre cf_hit at #1!
    session.add(Favorite(user_id=account["user"].id, type=0, song_id=seed.id, create_time=now))
    await session.flush()

    recs = await service.songs(session, account["user"].id, None)
    assert recs[0]["song_id"] == cf_hit.id

    # Deleting cf_hit cascades its similarity rows automatically
    await session.execute(delete(Song).where(Song.id == cf_hit.id))
    await session.flush()
    remaining = await session.scalar(
        select(SongSimilarity.similar_song_id).where(SongSimilarity.similar_song_id == cf_hit.id)
    )
    assert remaining is None
