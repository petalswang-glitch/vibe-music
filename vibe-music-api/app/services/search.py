"""Unified multi-entity search powered by pg_trgm GIN indexes + 4D scoring."""

import logging
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Album, Artist, Genre, PlayEvent, Playlist, Song, SongArtist, Style
from app.repositories import catalogue as repository
from app.schemas.search import (
    HotSearchItem,
    HotSearchResponse,
    SearchAlbumSection,
    SearchAlbumView,
    SearchArtistSection,
    SearchArtistView,
    SearchPlaylistSection,
    SearchPlaylistView,
    SearchSongSection,
    SearchSongView,
    SearchSort,
    SearchType,
    SuggestItem,
    SuggestResponse,
    UnifiedSearchResponse,
)
from app.services.pinyin_utils import extract_lyric_snippet
from app.services.recommend.profile import build_user_profile
from app.services.search_ranker import (
    compute_text_score,
    escape_like,
    normalize_text,
    score_song_hit,
    tokenize_query,
)

logger = logging.getLogger(__name__)

HOT_SEARCH_KEY = "search:hot:v1"
HOT_SEARCH_TTL = 7 * 24 * 3600
HOT_SEARCH_CAP = 200
SONG_CANDIDATE_CAP = 300
TRGM_MIN_LEN = 3
TRGM_SIM_THRESHOLD = 0.30
TRGM_WORD_THRESHOLD = 0.45


def _norm_col(column):
    return func.public.immutable_unaccent(column.collate("C"))


def _like_match(column, token: str):
    return _norm_col(column).like(f"%{escape_like(token)}%", escape="\\")


def _trgm_match(column, query_norm: str):
    return or_(
        func.public.word_similarity(query_norm, _norm_col(column)) >= TRGM_WORD_THRESHOLD,
        func.public.similarity(_norm_col(column), query_norm) >= TRGM_SIM_THRESHOLD,
    )


def _song_token_filter(token: str):
    co_artist_ids = (
        select(SongArtist.song_id)
        .join(Artist, Artist.id == SongArtist.artist_id)
        .where(
            or_(
                _like_match(Artist.name, token),
                _like_match(Artist.name_pinyin, token),
                _like_match(Artist.name_initials, token),
            )
        )
    )
    style_song_ids = (
        select(Genre.song_id)
        .join(Style, Style.id == Genre.style_id)
        .where(_like_match(Style.name, token))
    )
    clauses = [
        _like_match(Song.name, token),
        _like_match(Song.name_pinyin, token),
        _like_match(Song.name_initials, token),
        _like_match(Artist.name, token),
        _like_match(Artist.name_pinyin, token),
        _like_match(Artist.name_initials, token),
        _like_match(Song.album, token),
        Song.id.in_(co_artist_ids),
        Song.id.in_(style_song_ids),
    ]
    if len(token) >= 2:
        clauses.append(and_(Song.lyric.is_not(None), _like_match(Song.lyric, token)))
    return or_(*clauses)


async def _record_search_query(redis: Redis | None, raw_query: str) -> None:
    cleaned = " ".join(raw_query.strip().split())
    if redis is None or not (2 <= len(cleaned) <= 30):
        return
    try:
        await redis.zincrby(HOT_SEARCH_KEY, 1, cleaned)
        await redis.zremrangebyrank(HOT_SEARCH_KEY, 0, -(HOT_SEARCH_CAP + 1))
        await redis.expire(HOT_SEARCH_KEY, HOT_SEARCH_TTL)
    except RedisError:
        logger.warning("Hot search tracking write failed; ignoring")


async def _search_songs(
    session: AsyncSession,
    *,
    query_norm: str,
    tokens: list[str],
    user_id: int | None,
    sort: SearchSort,
    page_num: int,
    page_size: int,
) -> SearchSongSection:
    if not tokens:
        return SearchSongSection(total=0, items=[])

    base_sel = repository.song_selection().add_columns(
        Song.artist_id.label("_artist_id"),
        Song.audio_key.label("_audio_key"),
        Song.name_pinyin.label("_song_pinyin"),
        Song.name_initials.label("_song_initials"),
        Song.lyric.label("_lyric"),
        Artist.name_pinyin.label("_artist_pinyin"),
        Artist.name_initials.label("_artist_initials"),
    )
    exact_filter = (
        and_(*(_song_token_filter(tok) for tok in tokens))
        if len(tokens) > 1
        else _song_token_filter(tokens[0])
    )
    rows = await repository.mappings(
        session, base_sel.where(exact_filter).limit(SONG_CANDIDATE_CAP)
    )
    trgm_scores: dict[int, float] = {}

    # Typo-tolerant trigram fallback when exact/substring hits are sparse
    if len(rows) < 20 and len(query_norm) >= TRGM_MIN_LEN:
        seen_ids = {r["song_id"] for r in rows}
        sim_expr = func.greatest(
            func.public.similarity(_norm_col(Song.name), query_norm),
            func.coalesce(func.public.similarity(_norm_col(Artist.name), query_norm), 0.0),
            func.public.word_similarity(query_norm, _norm_col(Song.name)) * 0.9,
            func.coalesce(
                func.public.word_similarity(query_norm, _norm_col(Artist.name)) * 0.9, 0.0
            ),
        )
        fuzzy_rows = await repository.mappings(
            session,
            base_sel.add_columns(sim_expr.label("_trgm_sim"))
            .where(or_(_trgm_match(Song.name, query_norm), _trgm_match(Artist.name, query_norm)))
            .order_by(sim_expr.desc(), Song.id.asc())
            .limit(60),
        )
        for row in fuzzy_rows:
            sim = float(row.pop("_trgm_sim", 0.0) or 0.0)
            sid = row["song_id"]
            if sid not in seen_ids:
                rows.append(row)
                seen_ids.add(sid)
                trgm_scores[sid] = sim

    if not rows:
        return SearchSongSection(total=0, items=[])

    song_ids = [r["song_id"] for r in rows]
    song_styles: dict[int, set[int]] = {}
    song_style_names: dict[int, list[str]] = {}
    for sid, style_id, style_name in (
        await session.execute(
            select(Genre.song_id, Genre.style_id, Style.name)
            .join(Style, Style.id == Genre.style_id)
            .where(Genre.song_id.in_(song_ids))
        )
    ).all():
        song_styles.setdefault(sid, set()).add(style_id)
        song_style_names.setdefault(sid, []).append(style_name)

    song_artists: dict[int, set[int]] = {}
    song_artist_names: dict[int, list[str]] = {}
    song_artist_pinyins: dict[int, list[str]] = {}
    song_artist_initials: dict[int, list[str]] = {}
    for sid, aid, aname, apy, ainit in (
        await session.execute(
            select(
                SongArtist.song_id,
                SongArtist.artist_id,
                Artist.name,
                Artist.name_pinyin,
                Artist.name_initials,
            )
            .join(Artist, Artist.id == SongArtist.artist_id)
            .where(SongArtist.song_id.in_(song_ids))
        )
    ).all():
        song_artists.setdefault(sid, set()).add(aid)
        song_artist_names.setdefault(sid, []).append(aname)
        if apy:
            song_artist_pinyins.setdefault(sid, []).append(apy)
        if ainit:
            song_artist_initials.setdefault(sid, []).append(ainit)

    cutoff = datetime.now(UTC) - timedelta(days=30)
    hot_counts = {
        sid: int(cnt)
        for sid, cnt in (
            await session.execute(
                select(PlayEvent.song_id, func.count(PlayEvent.id))
                .where(
                    PlayEvent.song_id.in_(song_ids),
                    PlayEvent.created_at >= cutoff,
                    PlayEvent.source != "skip",
                )
                .group_by(PlayEvent.song_id)
            )
        ).all()
    }
    max_hot = max(hot_counts.values()) if hot_counts else 0
    profile = (
        await build_user_profile(session, user_id)
        if (user_id is not None and sort == "relevance")
        else None
    )

    ranked: list[tuple[tuple, dict]] = []
    for row in rows:
        sid = row["song_id"]
        primary_aid = row.pop("_artist_id")
        has_audio = bool(row.pop("_audio_key") or row.get("audio_url"))
        song_pinyin = row.pop("_song_pinyin", None)
        song_initials = row.pop("_song_initials", None)
        lyric = row.pop("_lyric", None)
        primary_apy = row.pop("_artist_pinyin", None)
        primary_ainit = row.pop("_artist_initials", None)
        artists_ids = set(song_artists.get(sid, set()))
        if primary_aid is not None:
            artists_ids.add(primary_aid)
        artist_names = list(song_artist_names.get(sid, []))
        if row.get("artist_name") and row["artist_name"] not in artist_names:
            artist_names.insert(0, row["artist_name"])
        artist_pinyins = list(song_artist_pinyins.get(sid, []))
        if primary_apy and primary_apy not in artist_pinyins:
            artist_pinyins.insert(0, primary_apy)
        artist_inits = list(song_artist_initials.get(sid, []))
        if primary_ainit and primary_ainit not in artist_inits:
            artist_inits.insert(0, primary_ainit)

        snippet = (
            extract_lyric_snippet(lyric, tokens, query_norm=query_norm)
            if (lyric and any(len(t) >= 2 for t in tokens))
            else None
        )
        t_score = compute_text_score(
            query_norm,
            tokens,
            title=row.get("song_name") or "",
            artist_names=artist_names,
            album=row.get("album") or "",
            style_names=song_style_names.get(sid, []),
            title_pinyin=song_pinyin,
            title_initials=song_initials,
            artist_pinyins=artist_pinyins,
            artist_initials=artist_inits,
            lyric_matched=bool(snippet),
            trgm_sim=trgm_scores.get(sid, 0.0),
        )
        # Only expose lyric preview when lyric meaningfully contributed or matched non-exact hits.
        row["matched_lyric"] = snippet if (snippet and t_score < 92.0) else None
        key = score_song_hit(
            text_score=t_score,
            sort=sort,
            profile=profile,
            song_styles=song_styles.get(sid, set()),
            song_artists=artists_ids,
            hot_count=hot_counts.get(sid, 0),
            max_hot=max_hot,
            has_audio=has_audio,
            release_time=row.get("release_time"),
            song_id=sid,
        )
        ranked.append((key, row))

    ranked.sort(key=lambda item: item[0], reverse=True)
    start = (page_num - 1) * page_size
    page_rows = [SearchSongView(**row) for _, row in ranked[start : start + page_size]]
    return SearchSongSection(total=len(ranked), items=page_rows)


def _rank_simple_entity(
    rows: list[dict], *, query_norm: str, tokens: list[str], field: str, id_field: str
) -> list[dict]:
    scored = []
    for row in rows:
        t_score = compute_text_score(
            query_norm,
            tokens,
            title=row.get(field) or "",
            artist_names=[row["artist_name"]] if row.get("artist_name") else [],
            title_pinyin=row.pop("_pinyin", None),
            title_initials=row.pop("_initials", None),
            trgm_sim=float(row.pop("_trgm_sim", 0.0) or 0.0),
        )
        scored.append(((round(t_score, 4), -row[id_field]), row))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [row for _, row in scored]


async def _search_artists(
    session: AsyncSession, query_norm: str, tokens: list[str], page_num: int, page_size: int
) -> SearchArtistSection:
    if not tokens:
        return SearchArtistSection(total=0, items=[])
    stmt = select(
        Artist.id.label("artist_id"),
        Artist.name.label("artist_name"),
        Artist.avatar,
        Artist.area,
        Artist.name_pinyin.label("_pinyin"),
        Artist.name_initials.label("_initials"),
        func.public.similarity(_norm_col(Artist.name), query_norm).label("_trgm_sim"),
    )
    cond = and_(
        *(
            or_(
                _like_match(Artist.name, t),
                _like_match(Artist.name_pinyin, t),
                _like_match(Artist.name_initials, t),
            )
            for t in tokens
        )
    )
    if len(query_norm) >= TRGM_MIN_LEN:
        cond = or_(cond, _trgm_match(Artist.name, query_norm))
    rows = await repository.mappings(session, stmt.where(cond).limit(100))
    ordered = _rank_simple_entity(
        rows, query_norm=query_norm, tokens=tokens, field="artist_name", id_field="artist_id"
    )
    start = (page_num - 1) * page_size
    return SearchArtistSection(
        total=len(ordered),
        items=[SearchArtistView(**r) for r in ordered[start : start + page_size]],
    )


async def _search_albums(
    session: AsyncSession, query_norm: str, tokens: list[str], page_num: int, page_size: int
) -> SearchAlbumSection:
    if not tokens:
        return SearchAlbumSection(total=0, items=[])
    stmt = (
        select(
            Album.id.label("album_id"),
            Album.title,
            Album.artist_id,
            Artist.name.label("artist_name"),
            Album.cover_url,
            Album.release_date,
            func.public.similarity(_norm_col(Album.title), query_norm).label("_trgm_sim"),
        )
        .outerjoin(Artist, Album.artist_id == Artist.id)
    )
    cond = and_(*((_like_match(Album.title, t) | _like_match(Artist.name, t)) for t in tokens))
    if len(query_norm) >= TRGM_MIN_LEN:
        cond = or_(cond, _trgm_match(Album.title, query_norm))
    rows = await repository.mappings(session, stmt.where(cond).limit(100))
    ordered = _rank_simple_entity(
        rows, query_norm=query_norm, tokens=tokens, field="title", id_field="album_id"
    )
    start = (page_num - 1) * page_size
    return SearchAlbumSection(
        total=len(ordered),
        items=[SearchAlbumView(**r) for r in ordered[start : start + page_size]],
    )


async def _search_playlists(
    session: AsyncSession, query_norm: str, tokens: list[str], page_num: int, page_size: int
) -> SearchPlaylistSection:
    if not tokens:
        return SearchPlaylistSection(total=0, items=[])
    stmt = select(
        Playlist.id.label("playlist_id"),
        Playlist.title,
        Playlist.cover_url,
        Playlist.style,
        func.public.similarity(_norm_col(Playlist.title), query_norm).label("_trgm_sim"),
    ).where(Playlist.visibility == "public")
    cond = and_(
        *((_like_match(Playlist.title, t) | _like_match(Playlist.style, t)) for t in tokens)
    )
    if len(query_norm) >= TRGM_MIN_LEN:
        cond = or_(cond, _trgm_match(Playlist.title, query_norm))
    rows = await repository.mappings(session, stmt.where(cond).limit(100))
    ordered = _rank_simple_entity(
        rows, query_norm=query_norm, tokens=tokens, field="title", id_field="playlist_id"
    )
    start = (page_num - 1) * page_size
    return SearchPlaylistSection(
        total=len(ordered),
        items=[SearchPlaylistView(**r) for r in ordered[start : start + page_size]],
    )


async def unified_search(
    session: AsyncSession,
    *,
    q: str,
    search_type: SearchType = "all",
    sort: SearchSort = "relevance",
    page_num: int = 1,
    page_size: int = 20,
    user_id: int | None = None,
    redis: Redis | None = None,
) -> UnifiedSearchResponse:
    query_clean = " ".join(q.strip().split())
    query_norm = normalize_text(query_clean)
    tokens = tokenize_query(query_clean)

    empty_songs = SearchSongSection(total=0, items=[])
    empty_artists = SearchArtistSection(total=0, items=[])
    empty_albums = SearchAlbumSection(total=0, items=[])
    empty_playlists = SearchPlaylistSection(total=0, items=[])

    if not tokens:
        return UnifiedSearchResponse(
            query=query_clean,
            type=search_type,
            sort=sort,
            songs=empty_songs,
            artists=empty_artists,
            albums=empty_albums,
            playlists=empty_playlists,
        )

    await _record_search_query(redis, query_clean)

    if search_type == "all":
        songs = await _search_songs(
            session,
            query_norm=query_norm,
            tokens=tokens,
            user_id=user_id,
            sort=sort,
            page_num=page_num,
            page_size=page_size,
        )
        artists = await _search_artists(session, query_norm, tokens, 1, 6)
        albums = await _search_albums(session, query_norm, tokens, 1, 6)
        playlists = await _search_playlists(session, query_norm, tokens, 1, 6)
        return UnifiedSearchResponse(
            query=query_clean,
            type=search_type,
            sort=sort,
            songs=songs,
            artists=artists,
            albums=albums,
            playlists=playlists,
        )

    songs = (
        await _search_songs(
            session,
            query_norm=query_norm,
            tokens=tokens,
            user_id=user_id,
            sort=sort,
            page_num=page_num,
            page_size=page_size,
        )
        if search_type == "song"
        else empty_songs
    )
    artists = (
        await _search_artists(session, query_norm, tokens, page_num, page_size)
        if search_type == "artist"
        else empty_artists
    )
    albums = (
        await _search_albums(session, query_norm, tokens, page_num, page_size)
        if search_type == "album"
        else empty_albums
    )
    playlists = (
        await _search_playlists(session, query_norm, tokens, page_num, page_size)
        if search_type == "playlist"
        else empty_playlists
    )
    return UnifiedSearchResponse(
        query=query_clean,
        type=search_type,
        sort=sort,
        songs=songs,
        artists=artists,
        albums=albums,
        playlists=playlists,
    )


async def suggest_search(
    session: AsyncSession, *, q: str, limit: int = 8
) -> SuggestResponse:
    query_clean = " ".join(q.strip().split())
    query_norm = normalize_text(query_clean)
    tokens = tokenize_query(query_clean)
    if not tokens:
        return SuggestResponse(query=query_clean, items=[])

    artists = await _search_artists(session, query_norm, tokens, 1, 3)
    songs = await _search_songs(
        session,
        query_norm=query_norm,
        tokens=tokens,
        user_id=None,
        sort="pure",
        page_num=1,
        page_size=5,
    )
    playlists = await _search_playlists(session, query_norm, tokens, 1, 2)

    items: list[SuggestItem] = []
    for a in artists.items:
        items.append(
            SuggestItem(
                kind="artist",
                id=a.artist_id,
                label=a.artist_name,
                subtitle="歌手",
                cover_url=a.avatar,
            )
        )
    for s in songs.items:
        items.append(
            SuggestItem(
                kind="song",
                id=s.song_id,
                label=s.song_name,
                subtitle=s.artist_name or s.album,
                cover_url=s.cover_url,
            )
        )
    for p in playlists.items:
        items.append(
            SuggestItem(
                kind="playlist",
                id=p.playlist_id,
                label=p.title,
                subtitle=p.style or "歌单",
                cover_url=p.cover_url,
            )
        )
    return SuggestResponse(query=query_clean, items=items[:limit])


async def hot_search(
    session: AsyncSession, redis: Redis | None, *, limit: int = 10
) -> HotSearchResponse:
    items: list[HotSearchItem] = []
    seen: set[str] = set()

    def add_item(keyword: str | None, source: str):
        if not keyword:
            return
        cleaned = keyword.strip()
        key = normalize_text(cleaned)
        if cleaned and key and key not in seen and len(items) < limit:
            seen.add(key)
            items.append(HotSearchItem(keyword=cleaned, source=source))

    if redis is not None:
        try:
            raw_terms = await redis.zrevrange(HOT_SEARCH_KEY, 0, limit - 1)
            for term in raw_terms or ():
                text = term.decode("utf-8", "ignore") if isinstance(term, bytes) else str(term)
                add_item(text, "query")
        except RedisError:
            logger.warning("Hot search read failed; falling back to charts")

    if len(items) < limit:
        cutoff = datetime.now(UTC) - timedelta(days=30)
        chart_names = await session.scalars(
            select(Song.name)
            .join(PlayEvent, PlayEvent.song_id == Song.id)
            .where(PlayEvent.created_at >= cutoff, PlayEvent.source != "skip")
            .group_by(Song.id, Song.name)
            .order_by(func.count(PlayEvent.id).desc(), Song.id.asc())
            .limit(limit)
        )
        for name in chart_names:
            add_item(name, "chart")

    if len(items) < limit:
        artist_names = await session.scalars(
            select(Artist.name)
            .join(Song, Song.artist_id == Artist.id)
            .group_by(Artist.id, Artist.name)
            .order_by(func.count(Song.id).desc(), Artist.id.asc())
            .limit(limit)
        )
        for name in artist_names:
            add_item(name, "artist")

    return HotSearchResponse(items=items)
