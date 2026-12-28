from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    String,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class Favorite(Base):
    __tablename__ = "tb_user_favorite"
    __table_args__ = (
        Index("ix_tb_user_favorite_user_id", "user_id"),
        Index("ix_tb_user_favorite_song_id", "song_id"),
        Index("ix_tb_user_favorite_playlist_id", "playlist_id"),
        Index(
            "uq_tb_user_favorite_user_song",
            "user_id",
            "song_id",
            unique=True,
            postgresql_where=text("type = 0"),
        ),
        Index(
            "uq_tb_user_favorite_user_playlist",
            "user_id",
            "playlist_id",
            unique=True,
            postgresql_where=text("type = 1"),
        ),
        CheckConstraint(
            "(type = 0 AND song_id IS NOT NULL AND playlist_id IS NULL) OR "
            "(type = 1 AND playlist_id IS NOT NULL AND song_id IS NULL)",
            name="ck_tb_user_favorite_target",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    type: Mapped[int] = mapped_column(SmallInteger)
    song_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    playlist_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_playlist.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    create_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Comment(Base):
    __tablename__ = "tb_comment"
    __table_args__ = (
        Index("ix_tb_comment_user_id", "user_id"),
        Index("ix_tb_comment_song_id", "song_id"),
        Index("ix_tb_comment_playlist_id", "playlist_id"),
        Index("ix_tb_comment_parent_id", "parent_id"),
        CheckConstraint(
            "(type = 0 AND song_id IS NOT NULL AND playlist_id IS NULL) OR "
            "(type = 1 AND playlist_id IS NOT NULL AND song_id IS NULL)",
            name="ck_tb_comment_target",
        ),
        CheckConstraint(
            "like_count IS NULL OR like_count >= 0",
            name="ck_tb_comment_like_non_negative",
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    song_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    playlist_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_playlist.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    content: Mapped[str] = mapped_column(String(255))
    create_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    type: Mapped[int] = mapped_column(SmallInteger)
    like_count: Mapped[int | None] = mapped_column(BigInteger)
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_comment.id", ondelete="CASCADE", onupdate="CASCADE"), nullable=True
    )
    status: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")


class CommentLike(Base):
    __tablename__ = "tb_comment_like"
    __table_args__ = (Index("ix_tb_comment_like_comment_id", "comment_id"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    comment_id: Mapped[int] = mapped_column(
        ForeignKey("tb_comment.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    create_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Banner(Base):
    __tablename__ = "tb_banner"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    banner_url: Mapped[str] = mapped_column(String(255))
    status: Mapped[int] = mapped_column(SmallInteger)
    banner_key: Mapped[str | None] = mapped_column(String(1024))


class Feedback(Base):
    __tablename__ = "tb_feedback"
    __table_args__ = (Index("ix_tb_feedback_user_id", "user_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("tb_user.id", ondelete="RESTRICT", onupdate="CASCADE")
    )
    feedback: Mapped[str] = mapped_column(String(255))
    create_time: Mapped[datetime] = mapped_column(DateTime(timezone=True))
