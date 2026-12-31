"""Unit and integration tests for Batch 2: Chinese pinyin/lyric search & negative feedback."""

from datetime import UTC, date, datetime

from test_account import account as account
from test_account import bearer, login

from app.models import Artist, Favorite, Genre, PlayEvent, Song, Style
from app.services import recommendation as rec_service
from app.services.pinyin_utils import build_pinyin_fields, extract_lyric_snippet, strip_lrc_lines
from app.services.recommend.profile import UserProfile
from app.services.recommend.ranker import score_candidates
from app.services.search_ranker import compute_text_score


def test_pinyin_fields_and_lyric_snippet_extraction():
    assert build_pinyin_fields("周杰伦") == ("zhoujielun", "zjl")
    assert build_pinyin_fields("晴天") == ("qingtian", "qt")
    assert build_pinyin_fields("周杰伦 Jay") == ("zhoujielun jay", "zjlj")
    assert build_pinyin_fields("Ed Sheeran") == ("ed sheeran", "es")
    assert build_pinyin_fields("   ") == (None, None)

    lrc = (
        "[ti:晴天]\n[ar:周杰伦]\n"
        "[00:28.50]故事的小黄花\n"
        "[00:32.10]从出生那年就飘着\n"
        "[00:36.00]童年的荡秋千\n"
    )
    assert strip_lrc_lines(lrc) == ["故事的小黄花", "从出生那年就飘着", "童年的荡秋千"]
    assert extract_lyric_snippet(lrc, ["小黄花"], query_norm="小黄花") == "故事的小黄花"
    assert extract_lyric_snippet(lrc, ["不存在的歌词"]) is None


def test_pinyin_and_lyric_score_hierarchy_and_negative_feedback_ranker():
    exact_cn = compute_text_score("晴天", ["晴天"], title="晴天", artist_names=["周杰伦"])
    pinyin_exact = compute_text_score(
        "qingtian",
        ["qingtian"],
        title="晴天",
        artist_names=["周杰伦"],
        title_pinyin="qingtian",
        title_initials="qt",
    )
    lyric_hit = compute_text_score(
        "小黄花",
        ["小黄花"],
        title="晴天",
        artist_names=["周杰伦"],
        lyric_matched=True,
    )
    assert exact_cn > pinyin_exact > lyric_hit > 0

    profile = UserProfile(
        user_id=1,
        skipped_song_ids={2},
        style_weights={10: 5.0},
        negative_style_weights={20: 2.0},
        negative_artist_weights={200: 2.0},
    )
    today = date(2026, 6, 1)
    rows = [
        {"song_id": 1, "artist_id": 100, "release_time": today, "has_audio": True},
        {"song_id": 2, "artist_id": 100, "release_time": today, "has_audio": True},
        {"song_id": 3, "artist_id": 200, "release_time": today, "has_audio": True},
    ]
    personal, exploration = score_candidates(
        rows,
        profile=profile,
        song_styles={1: {10}, 2: {10}, 3: {20}},
        song_artists={1: {100}, 2: {100}, 3: {200}},
        hot_counts={},
        exposed_ids=set(),
        today=today,
    )
    # Song 1 (clean positive match) strictly beats Song 2 (skipped -0.25)
    assert [c.song_id for c in personal] == [1, 2]
    # Song 3 (disliked style/artist) receives negative score in exploration pool
    assert exploration[0].song_id == 3 and exploration[0].score < personal[1].score


async def test_pinyin_and_lyric_search_end_to_end(account):
    session = account["session"]
    client = account["client"]
    tag = account["tag"]
    jay = Artist(name="周杰伦", area=f"TW-{tag}")
    session.add(jay)
    await session.flush()

    qingtian = Song(
        artist_id=jay.id,
        name="晴天",
        album=f"叶惠美 {tag}",
        lyric="[ti:晴天]\n[00:28.50]故事的小黄花\n[00:32.00]从出生那年就飘着",
        release_time=date(2003, 7, 31),
    )
    session.add(qingtian)
    await session.flush()
    assert jay.name_pinyin == "zhoujielun" and jay.name_initials == "zjl"
    assert qingtian.name_pinyin == "qingtian" and qingtian.name_initials == "qt"

    # Initials "zjl" finds 周杰伦 in both search and suggest
    by_init = (await client.get("/v1/search", params={"q": "zjl"})).json()["data"]
    assert jay.id in {a["artistId"] for a in by_init["artists"]["items"]}
    assert qingtian.id in {s["songId"] for s in by_init["songs"]["items"]}

    sug = (await client.get("/v1/search/suggest", params={"q": "zjl"})).json()["data"]
    assert any(item["kind"] == "artist" and item["id"] == jay.id for item in sug["items"])

    # Full pinyin "qingtian" finds 晴天
    by_py = (await client.get("/v1/search", params={"q": "qingtian", "type": "song"})).json()[
        "data"
    ]
    assert qingtian.id in {s["songId"] for s in by_py["songs"]["items"]}

    # Lyric snippet search finds 晴天 and returns clean matchedLyric without timestamps
    by_lrc = (await client.get("/v1/search", params={"q": "故事的小黄花", "type": "song"})).json()[
        "data"
    ]
    hit = next(s for s in by_lrc["songs"]["items"] if s["songId"] == qingtian.id)
    assert hit["matchedLyric"] == "故事的小黄花"


async def test_dislike_and_skip_negative_feedback_end_to_end(account):
    session = account["session"]
    client = account["client"]
    tag = account["tag"]
    token = await login(account)

    s_good = Style(name=f"nf-good-{tag}")
    s_bad = Style(name=f"nf-bad-{tag}")
    a_good = Artist(name=f"GoodArtist {tag}")
    a_bad = Artist(name=f"BadArtist {tag}")
    session.add_all([s_good, s_bad, a_good, a_bad])
    await session.flush()

    seed = Song(artist_id=a_good.id, name="Seed", album="A", release_time=date(2025, 1, 1))
    liked_cand = Song(artist_id=a_good.id, name="Keep Me", album="A", release_time=date(2025, 1, 1))
    skipped_cand = Song(
        artist_id=a_good.id, name="Skip Me", album="A", release_time=date(2025, 1, 2)
    )
    disliked_cand = Song(
        artist_id=a_bad.id, name="Hide Me", album="B", release_time=date(2025, 1, 3)
    )
    session.add_all([seed, liked_cand, skipped_cand, disliked_cand])
    await session.flush()
    session.add_all([
        Genre(song_id=seed.id, style_id=s_good.id),
        Genre(song_id=liked_cand.id, style_id=s_good.id),
        Genre(song_id=skipped_cand.id, style_id=s_good.id),
        Genre(song_id=disliked_cand.id, style_id=s_bad.id),
    ])
    session.add(
        Favorite(user_id=account["user"].id, type=0, song_id=seed.id, create_time=datetime.now(UTC))
    )
    await session.flush()

    # Dislike hides song completely from recommendations
    res = await client.post(
        "/v1/recommend/dislike",
        json={"songId": disliked_cand.id, "reason": "not_interested"},
        headers=bearer(token),
    )
    assert res.status_code == 200 and res.json()["data"]["disliked"] is True

    # Skip demotes skipped_cand below liked_cand, deduplicates (30m), and skips charts
    sk1 = await client.post(
        f"/song/{skipped_cand.id}/skip", json={"playedMs": 5000}, headers=bearer(token)
    )
    sk2 = await client.post(
        f"/song/{skipped_cand.id}/skip", json={"playedMs": 6000}, headers=bearer(token)
    )
    assert sk1.json()["data"]["recorded"] is True
    assert sk2.json()["data"]["recorded"] is False

    recs = await rec_service.songs(session, account["user"].id, account["redis"])
    rec_ids = [r["song_id"] for r in recs]
    assert disliked_cand.id not in rec_ids
    assert rec_ids.index(liked_cand.id) < rec_ids.index(skipped_cand.id)

    # Skip event must NOT count toward 7d hot charts
    session.add(PlayEvent(user_id=None, song_id=liked_cand.id, created_at=datetime.now(UTC)))
    await session.flush()
    charts = (await client.get("/v1/songs/charts", params={"window": "7d"})).json()["data"]["items"]
    chart_ids = [item["songId"] for item in charts]
    assert skipped_cand.id not in chart_ids

    # Undo dislike restores song eligibility
    undo = await client.delete(
        f"/v1/recommend/dislike/{disliked_cand.id}", headers=bearer(token)
    )
    assert undo.status_code == 200 and undo.json()["data"]["removed"] is True
