from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class PlayEvent(Base):
    __tablename__ = "tb_play_events"
    __table_args__ = (
        Index("ix_tb_play_events_created_song", "created_at", "song_id"),
        Index("ix_tb_play_events_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_user.id", ondelete="SET NULL", onupdate="CASCADE"), nullable=True
    )
    song_id: Mapped[int] = mapped_column(
        ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    played_ms: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    source: Mapped[str] = mapped_column(String(32), default="player", server_default="player")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AuditLog(Base):
    __tablename__ = "tb_audit_logs"
    __table_args__ = (Index("ix_tb_audit_logs_created_at", "created_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    actor_admin_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_admin.id", ondelete="SET NULL", onupdate="CASCADE"), nullable=True
    )
    action: Mapped[str] = mapped_column(String(64))
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class MediaGcOutbox(Base):
    __tablename__ = "tb_media_gc_outbox"
    __table_args__ = (Index("ix_tb_media_gc_status_retry", "status", "next_retry_at"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    object_key: Mapped[str] = mapped_column(String(1024), unique=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    next_retry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DigitalDrop(Base):
    __tablename__ = "tb_digital_drops"
    __table_args__ = (
        CheckConstraint("total_stock >= 0", name="ck_tb_digital_drops_total_non_neg"),
        CheckConstraint("remaining_stock >= 0", name="ck_tb_digital_drops_rem_non_neg"),
        CheckConstraint("remaining_stock <= total_stock", name="ck_tb_digital_drops_bounds"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    album_id: Mapped[int | None] = mapped_column(
        ForeignKey("tb_album.id", ondelete="SET NULL", onupdate="CASCADE"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(120))
    subtitle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cover_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    total_stock: Mapped[int] = mapped_column(Integer)
    remaining_stock: Mapped[int] = mapped_column(Integer)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DropOrder(Base):
    __tablename__ = "tb_drop_orders"
    __table_args__ = (
        UniqueConstraint("drop_id", "user_id", name="uq_tb_drop_orders_drop_user"),
        Index("ix_tb_drop_orders_user_created", "user_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    order_no: Mapped[str] = mapped_column(String(64), unique=True)
    drop_id: Mapped[int] = mapped_column(
        ForeignKey("tb_digital_drops.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(16), default="confirmed", server_default="confirmed")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
