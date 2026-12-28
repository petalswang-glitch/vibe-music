from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from app.core.security import BusinessError
from app.models import Comment, CommentLike, Feedback, User


async def add_comment(session, user_id, target_id, content, *, playlist=False, parent_id=None):
    if parent_id is not None:
        parent = await session.get(Comment, parent_id)
        expected_type = int(playlist)
        parent_target = (
            parent.playlist_id if (parent and playlist) else (parent.song_id if parent else None)
        )
        if parent is None or parent.type != expected_type or parent_target != target_id:
            raise BusinessError("回复目标不存在")
        if parent.parent_id is not None:
            raise BusinessError("暂不支持超过两层的嵌套回复")
    session.add(
        Comment(
            user_id=user_id,
            song_id=None if playlist else target_id,
            playlist_id=target_id if playlist else None,
            type=int(playlist),
            content=content,
            create_time=datetime.now(UTC),
            like_count=0,
            parent_id=parent_id,
            status=0,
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


async def list_comments_cursor(
    session,
    *,
    target_type: str,
    target_id: int,
    cursor: int | None = None,
    limit: int = 20,
    user_id: int | None = None,
) -> dict:
    is_playlist = target_type == "playlist"
    condition = (
        (Comment.type == int(is_playlist))
        & (Comment.playlist_id == target_id if is_playlist else Comment.song_id == target_id)
        & (Comment.parent_id.is_(None))
        & (Comment.status == 0)
    )
    if cursor is not None:
        condition = condition & (Comment.id < cursor)
    page_limit = min(max(limit, 1), 50)
    stmt = (
        select(
            Comment.id.label("comment_id"),
            User.username,
            User.user_avatar,
            Comment.content,
            Comment.create_time,
            Comment.like_count,
            Comment.parent_id,
        )
        .outerjoin(User, Comment.user_id == User.id)
        .where(condition)
        .order_by(Comment.id.desc())
        .limit(page_limit + 1)
    )
    raw_parents = [dict(r) for r in (await session.execute(stmt)).mappings().all()]
    has_more = len(raw_parents) > page_limit
    parents = raw_parents[:page_limit]
    parent_ids = [r["comment_id"] for r in parents]

    replies_map: dict[int, list[dict]] = {}
    all_ids = list(parent_ids)
    if parent_ids:
        reply_stmt = (
            select(
                Comment.id.label("comment_id"),
                User.username,
                User.user_avatar,
                Comment.content,
                Comment.create_time,
                Comment.like_count,
                Comment.parent_id,
            )
            .outerjoin(User, Comment.user_id == User.id)
            .where(Comment.parent_id.in_(parent_ids), Comment.status == 0)
            .order_by(Comment.id.asc())
        )
        for reply in (await session.execute(reply_stmt)).mappings().all():
            item = dict(reply)
            all_ids.append(item["comment_id"])
            replies_map.setdefault(item["parent_id"], []).append(item)

    liked_ids: set[int] = set()
    if user_id is not None and all_ids:
        liked_ids = set(
            await session.scalars(
                select(CommentLike.comment_id).where(
                    CommentLike.user_id == user_id,
                    CommentLike.comment_id.in_(all_ids),
                )
            )
        )

    def serialize(row: dict) -> dict:
        return {
            "commentId": row["comment_id"],
            "username": row["username"],
            "userAvatar": row["user_avatar"],
            "content": row["content"],
            "createTime": row["create_time"].date().isoformat(),
            "likeCount": row["like_count"],
            "likedByMe": row["comment_id"] in liked_ids,
            "parentId": row["parent_id"],
        }

    items = [
        {
            **serialize(parent),
            "replies": [serialize(reply) for reply in replies_map.get(parent["comment_id"], [])],
        }
        for parent in parents
    ]
    next_cursor = parents[-1]["comment_id"] if has_more and parents else None
    return {"items": items, "nextCursor": next_cursor}
