from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert

from app.core.security import BusinessError
from app.models import ListeningHistory, PlayEvent, Song, UserDislike
from app.repositories import catalogue as repository


async def record_listening(session, user_id: int, song_id: int):
    song = await session.scalar(select(Song).where(Song.id == song_id).with_for_update())
    if song is None or not song.audio_key:
        raise BusinessError("音频资源不可用")
    now = datetime.now(UTC)
    statement = insert(ListeningHistory).values(
        user_id=user_id, song_id=song_id, play_count=1, last_played_at=now
    )
    updated = await session.scalar(
        statement.on_conflict_do_update(
            index_elements=[ListeningHistory.user_id, ListeningHistory.song_id],
            set_={"play_count": ListeningHistory.play_count + 1, "last_played_at": now},
            where=ListeningHistory.last_played_at <= now - timedelta(minutes=30),
        ).returning(ListeningHistory.song_id)
    )
    if updated is not None:
        session.add(
            PlayEvent(
                user_id=user_id,
                song_id=song_id,
                played_ms=0,
                source="player",
                created_at=now,
            )
        )
    await session.commit()


async def recent_song_ids(session, user_id: int):
    return list(
        await session.scalars(
            select(ListeningHistory.song_id)
            .where(ListeningHistory.user_id == user_id)
            .order_by(ListeningHistory.last_played_at.desc(), ListeningHistory.song_id.desc())
            .limit(100)
        )
    )


async def list_history(
    session,
    user_id: int,
    *,
    page_num: int = 1,
    page_size: int = 20,
) -> tuple[int, list[dict]]:
    statement = (
        repository.song_selection()
        .add_columns(
            ListeningHistory.play_count,
            ListeningHistory.last_played_at,
        )
        .join(ListeningHistory, ListeningHistory.song_id == Song.id)
        .where(ListeningHistory.user_id == user_id)
    )
    return await repository.page(
        session,
        statement,
        page_num,
        page_size,
        (ListeningHistory.last_played_at.desc(), ListeningHistory.song_id.desc()),
    )


async def delete_history_song(session, user_id: int, song_id: int) -> bool:
    result = await session.execute(
        delete(ListeningHistory).where(
            ListeningHistory.user_id == user_id,
            ListeningHistory.song_id == song_id,
        )
    )
    await session.commit()
    return bool(result.rowcount)


async def clear_history(session, user_id: int) -> int:
    result = await session.execute(
        delete(ListeningHistory).where(ListeningHistory.user_id == user_id)
    )
    await session.commit()
    return int(result.rowcount or 0)


async def record_skip(session, user_id: int, song_id: int, *, played_ms: int = 0) -> bool:
    song = await session.scalar(select(Song.id).where(Song.id == song_id))
    if song is None:
        raise BusinessError("歌曲不存在")
    now = datetime.now(UTC)
    recent = await session.scalar(
        select(PlayEvent.id)
        .where(
            PlayEvent.user_id == user_id,
            PlayEvent.song_id == song_id,
            PlayEvent.source == "skip",
            PlayEvent.created_at >= now - timedelta(minutes=30),
        )
        .limit(1)
    )
    if recent is not None:
        return False
    session.add(
        PlayEvent(
            user_id=user_id,
            song_id=song_id,
            played_ms=max(0, min(played_ms, 30_000)),
            source="skip",
            created_at=now,
        )
    )
    await session.commit()
    return True


async def dislike_song(
    session, user_id: int, song_id: int, *, reason: str | None = None
) -> None:
    song = await session.scalar(select(Song.id).where(Song.id == song_id))
    if song is None:
        raise BusinessError("歌曲不存在")
    now = datetime.now(UTC)
    cleaned_reason = reason.strip()[:64] if reason and reason.strip() else None
    stmt = (
        insert(UserDislike)
        .values(user_id=user_id, song_id=song_id, reason=cleaned_reason, created_at=now)
        .on_conflict_do_update(
            index_elements=[UserDislike.user_id, UserDislike.song_id],
            set_={"reason": cleaned_reason, "created_at": now},
        )
    )
    await session.execute(stmt)
    await session.commit()


async def undislike_song(session, user_id: int, song_id: int) -> bool:
    result = await session.execute(
        delete(UserDislike).where(
            UserDislike.user_id == user_id,
            UserDislike.song_id == song_id,
        )
    )
    await session.commit()
    return bool(result.rowcount)
