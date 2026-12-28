from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.core.security import BusinessError
from app.models import Comment, CommentLike, Feedback


async def add_comment(session, user_id, target_id, content, *, playlist=False):
    session.add(
        Comment(
            user_id=user_id,
            song_id=None if playlist else target_id,
            playlist_id=target_id if playlist else None,
            type=int(playlist),
            content=content,
            create_time=datetime.now(UTC),
            like_count=0,
        )
    )
    try:
        await session.commit()
    except IntegrityError:
        # A missing/deleted target should return a business failure, not an FK 500.
        await session.rollback()
        raise BusinessError("添加失败") from None


async def count_like(session, user_id, comment_id, delta):
    # Serialize like toggles per comment and persist a per-user ledger so votes
    # are idempotent and can never drop below zero.
    comment = await session.scalar(
        select(Comment).where(Comment.id == comment_id).with_for_update()
    )
    if comment is None:
        raise BusinessError("NOT_FOUND")
    if delta > 0:
        inserted = await session.scalar(
            insert(CommentLike)
            .values(user_id=user_id, comment_id=comment_id, create_time=datetime.now(UTC))
            .on_conflict_do_nothing(index_elements=[CommentLike.user_id, CommentLike.comment_id])
            .returning(CommentLike.comment_id)
        )
        if inserted is not None:
            await session.execute(
                update(Comment)
                .where(Comment.id == comment_id)
                .values(like_count=func.coalesce(Comment.like_count, 0) + 1)
            )
    else:
        removed = await session.scalar(
            delete(CommentLike)
            .where(CommentLike.user_id == user_id, CommentLike.comment_id == comment_id)
            .returning(CommentLike.comment_id)
        )
        if removed is not None:
            await session.execute(
                update(Comment)
                .where(Comment.id == comment_id)
                .values(like_count=func.greatest(0, func.coalesce(Comment.like_count, 0) - 1))
            )
    await session.commit()


async def delete_comment(session, user_id, comment_id):
    row = await session.scalar(select(Comment).where(Comment.id == comment_id).with_for_update())
    if row is None:
        raise BusinessError("NOT_FOUND")
    if row.user_id != user_id:
        raise BusinessError("您没有权限访问此资源")
    await session.execute(delete(Comment).where(Comment.id == comment_id))
    await session.commit()


async def add_feedback(session, user_id, content):
    session.add(Feedback(user_id=user_id, feedback=content, create_time=datetime.now(UTC)))
    await session.commit()
