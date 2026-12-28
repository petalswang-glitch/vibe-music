"""The four original VibeAgent catalogue queries, independent of the model runtime."""

from sqlalchemy import func, or_, select

from app.models import Artist, Genre, Song, Style
from app.repositories.catalogue import contains, equivalent, song_selection
from app.schemas.catalogue import RecommendedSongView


async def _songs(session, statement):
    rows = (await session.execute(statement)).mappings().all()
    # Original tools return SongVO, with a nullable (not personalized) likeStatus.
    return [RecommendedSongView(**row).model_dump(mode="json", by_alias=True) for row in rows]


async def search_songs(session, keyword: str | None):
    if keyword is None or keyword == "":
        return []
    statement = (
        song_selection()
        .where(
            or_(
                contains(Song.name, keyword),
                contains(Artist.name, keyword),
                contains(Song.album, keyword),
            )
        )
        .order_by(Song.release_time.desc().nulls_last(), Song.id.desc())
        .limit(10)
    )
    return await _songs(session, statement)


async def recommend_songs_by_style(session, style: str | None):
    if style is None or not style.strip():
        return []
    # Unified source of truth with main recommendation engine: query tb_genre + tb_style.
    statement = (
        song_selection()
        .where(
            Song.id.in_(
                select(Genre.song_id)
                .join(Style, Style.id == Genre.style_id)
                .where(equivalent(Style.name, style.strip()))
            )
        )
        .order_by(Song.id)
        .limit(10)
    )
    return await _songs(session, statement)


async def get_hot_songs(session):
    # Prefer real 30-day play events; top up with random catalogue rows for cold start.
    from app.services.charts import top_songs

    ranked = await top_songs(session, window="30d", limit=20)
    rows = [RecommendedSongView(**row).model_dump(mode="json", by_alias=True) for row in ranked]
    if len(rows) < 20:
        seen = {item["songId"] for item in rows}
        fallback_stmt = song_selection()
        if seen:
            fallback_stmt = fallback_stmt.where(Song.id.not_in(seen))
        fallback = await _songs(
            session, fallback_stmt.order_by(func.random()).limit(20 - len(rows))
        )
        rows.extend(fallback)
    return rows


async def list_styles(session):
    return list(await session.scalars(select(Style.name).order_by(Style.id)))
