from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ListeningHistory(Base):
    __tablename__ = "tb_listening_history"
    __table_args__ = (Index("ix_listening_history_user_time", "user_id", "last_played_at"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    song_id: Mapped[int] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    play_count: Mapped[int] = mapped_column(BigInteger)
    last_played_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SongSimilarity(Base):
    __tablename__ = "tb_song_similarity"
    __table_args__ = (
        Index("ix_song_similarity_song_score", "song_id", "score"),
        CheckConstraint("song_id <> similar_song_id", name="ck_song_similarity_not_self"),
        CheckConstraint("score > 0 AND score <= 1", name="ck_song_similarity_score_range"),
        CheckConstraint("co_count >= 1", name="ck_song_similarity_co_count_positive"),
    )

    song_id: Mapped[int] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    similar_song_id: Mapped[int] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    score: Mapped[float] = mapped_column(Float, nullable=False)
    co_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class UserDislike(Base):
    __tablename__ = "tb_user_dislike"
    __table_args__ = (Index("ix_tb_user_dislike_user_created", "user_id", "created_at"),)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    song_id: Mapped[int] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
