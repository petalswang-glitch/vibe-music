from datetime import UTC, date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    event,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.services.pinyin_utils import build_pinyin_fields


class Artist(Base):
    __tablename__ = "tb_artist"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), index=True)
    name_pinyin: Mapped[str | None] = mapped_column(String(512), nullable=True)
    name_initials: Mapped[str | None] = mapped_column(String(128), nullable=True)
    gender: Mapped[int | None] = mapped_column(Integer)
    avatar: Mapped[str | None] = mapped_column(String(255))
    birth: Mapped[date | None] = mapped_column(Date)
    area: Mapped[str | None] = mapped_column(String(30))
    introduction: Mapped[str | None] = mapped_column(String(255))
    avatar_key: Mapped[str | None] = mapped_column(String(1024))


class Album(Base):
    __tablename__ = "tb_album"
    __table_args__ = (
        Index("uq_tb_album_artist_title", "artist_id", "title", unique=True),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    artist_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_artist.id", ondelete="SET NULL", onupdate="CASCADE"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(255))
    cover_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cover_key: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    release_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    introduction: Mapped[str | None] = mapped_column(Text, nullable=True)


class Song(Base):
    __tablename__ = "tb_song"
    __table_args__ = (
        Index("ix_tb_song_artist_id", "artist_id"),
        Index("ix_tb_song_album_id", "album_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    artist_id: Mapped[int] = mapped_column(
        ForeignKey("tb_artist.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    album_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_album.id", ondelete="SET NULL", onupdate="CASCADE"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(255))
    name_pinyin: Mapped[str | None] = mapped_column(String(512), nullable=True)
    name_initials: Mapped[str | None] = mapped_column(String(128), nullable=True)
    album: Mapped[str] = mapped_column(String(255))
    lyric: Mapped[str | None] = mapped_column(Text)
    duration: Mapped[str | None] = mapped_column(String(10))
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    style: Mapped[str | None] = mapped_column(String(255))
    cover_url: Mapped[str | None] = mapped_column(String(255))
    audio_url: Mapped[str | None] = mapped_column(String(255))
    cover_key: Mapped[str | None] = mapped_column(String(1024))
    audio_key: Mapped[str | None] = mapped_column(String(1024))
    release_time: Mapped[date | None] = mapped_column(Date, nullable=True)


class SongArtist(Base):
    __tablename__ = "tb_song_artist"
    __table_args__ = (Index("ix_tb_song_artist_artist_id", "artist_id"),)

    song_id: Mapped[int] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    artist_id: Mapped[int] = mapped_column(
        ForeignKey("tb_artist.id", ondelete="CASCADE", onupdate="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(32), default="primary", server_default="primary")
    position: Mapped[int] = mapped_column(Integer, default=1, server_default="1")


class Style(Base):
    __tablename__ = "tb_style"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(String(50, collation="legacy_ci"), unique=True)


class Genre(Base):
    __tablename__ = "tb_genre"
    __table_args__ = (Index("ix_tb_genre_style_id", "style_id"),)

    song_id: Mapped[int] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="RESTRICT"), primary_key=True
    )
    style_id: Mapped[int] = mapped_column(
        ForeignKey("tb_style.id", ondelete="CASCADE", onupdate="RESTRICT"), primary_key=True
    )


class Playlist(Base):
    __tablename__ = "tb_playlist"
    __table_args__ = (
        Index("ix_tb_playlist_owner_id", "owner_id"),
        CheckConstraint("visibility IN ('public', 'private')", name="ck_tb_playlist_visibility"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    title: Mapped[str] = mapped_column(String(255))
    cover_url: Mapped[str | None] = mapped_column(String(255))
    introduction: Mapped[str | None] = mapped_column(Text)
    style: Mapped[str | None] = mapped_column(String(255))
    cover_key: Mapped[str | None] = mapped_column(String(1024))
    owner_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE"), nullable=True
    )
    visibility: Mapped[str] = mapped_column(String(16), default="public", server_default="public")
    is_official: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    create_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    update_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )


class PlaylistBinding(Base):
    __tablename__ = "tb_playlist_binding"
    __table_args__ = (Index("ix_tb_playlist_binding_song_id", "song_id"),)

    playlist_id: Mapped[int] = mapped_column(
        ForeignKey("tb_playlist.id", ondelete="CASCADE", onupdate="RESTRICT"), primary_key=True
    )
    song_id: Mapped[int] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="RESTRICT"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


def _sync_pinyin_fields(_mapper, _connection, target):
    pinyin, initials = build_pinyin_fields(getattr(target, "name", None))
    target.name_pinyin = pinyin
    target.name_initials = initials


for _model in (Artist, Song):
    event.listen(_model, "before_insert", _sync_pinyin_fields)
    event.listen(_model, "before_update", _sync_pinyin_fields)
