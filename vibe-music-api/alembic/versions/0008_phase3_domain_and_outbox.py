"""Add Phase 3 user playlists, albums, song credits, replies, play events, audit, and media GC."""

import sqlalchemy as sa

from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    # 1. Extend tb_playlist for user-owned playlists and visibility control.
    op.add_column(
        "tb_playlist",
        sa.Column(
            "owner_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE"),
            nullable=True,
        ),
    )
    op.add_column(
        "tb_playlist",
        sa.Column("visibility", sa.String(16), nullable=False, server_default="public"),
    )
    op.add_column(
        "tb_playlist",
        sa.Column("is_official", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column(
        "tb_playlist",
        sa.Column(
            "create_time",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.add_column(
        "tb_playlist",
        sa.Column(
            "update_time",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_check_constraint(
        "ck_tb_playlist_visibility",
        "tb_playlist",
        "visibility IN ('public', 'private')",
    )
    op.create_index("ix_tb_playlist_owner_id", "tb_playlist", ["owner_id"])

    # 2. Normalized Album entity and song_artist credit mapping.
    op.create_table(
        "tb_album",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "artist_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_artist.id", ondelete="SET NULL", onupdate="CASCADE"),
            nullable=True,
        ),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("cover_url", sa.String(255), nullable=True),
        sa.Column("cover_key", sa.String(1024), nullable=True),
        sa.Column("release_date", sa.Date(), nullable=True),
        sa.Column("introduction", sa.Text(), nullable=True),
    )
    op.create_index(
        "uq_tb_album_artist_title", "tb_album", ["artist_id", "title"], unique=True
    )
    op.add_column(
        "tb_song",
        sa.Column(
            "album_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_album.id", ondelete="SET NULL", onupdate="CASCADE"),
            nullable=True,
        ),
    )
    op.create_index("ix_tb_song_album_id", "tb_song", ["album_id"])

    op.create_table(
        "tb_song_artist",
        sa.Column(
            "song_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "artist_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_artist.id", ondelete="CASCADE", onupdate="CASCADE"),
            primary_key=True,
        ),
        sa.Column("role", sa.String(32), nullable=False, server_default="primary"),
        sa.Column("position", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index("ix_tb_song_artist_artist_id", "tb_song_artist", ["artist_id"])

    # 3. Backfill albums and primary song_artist rows from existing songs.
    op.execute(
        """
        INSERT INTO tb_album (artist_id, title, cover_url, cover_key, release_date)
        SELECT DISTINCT ON (s.artist_id, s.album)
            s.artist_id, s.album, s.cover_url, s.cover_key, s.release_time
        FROM tb_song s
        WHERE s.album IS NOT NULL AND btrim(s.album) <> ''
        ORDER BY s.artist_id, s.album, s.release_time ASC NULLS LAST, s.id ASC
        ON CONFLICT DO NOTHING
        """
    )
    op.execute(
        """
        UPDATE tb_song s
        SET album_id = a.id
        FROM tb_album a
        WHERE a.artist_id = s.artist_id AND a.title = s.album
        """
    )
    op.execute(
        """
        INSERT INTO tb_song_artist (song_id, artist_id, role, position)
        SELECT id, artist_id, 'primary', 1
        FROM tb_song
        ON CONFLICT DO NOTHING
        """
    )

    # 4. Comment replies (2-level threading) and moderation status.
    op.add_column(
        "tb_comment",
        sa.Column(
            "parent_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_comment.id", ondelete="CASCADE", onupdate="CASCADE"),
            nullable=True,
        ),
    )
    op.add_column(
        "tb_comment",
        sa.Column("status", sa.SmallInteger(), nullable=False, server_default="0"),
    )
    op.create_index("ix_tb_comment_parent_id", "tb_comment", ["parent_id"])

    # 5. Append-only play events for real 7d/30d charts.
    op.create_table(
        "tb_play_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_user.id", ondelete="SET NULL", onupdate="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "song_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"),
            nullable=False,
        ),
        sa.Column("played_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("source", sa.String(32), nullable=False, server_default="player"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_tb_play_events_created_song", "tb_play_events", ["created_at", "song_id"])
    op.create_index("ix_tb_play_events_user_created", "tb_play_events", ["user_id", "created_at"])

    # 6. Admin audit logs and media garbage-collection outbox.
    op.create_table(
        "tb_audit_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "actor_admin_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_admin.id", ondelete="SET NULL", onupdate="CASCADE"),
            nullable=True,
        ),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target_type", sa.String(32), nullable=False),
        sa.Column("target_id", sa.String(64), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_tb_audit_logs_created_at", "tb_audit_logs", ["created_at"])

    op.create_table(
        "tb_media_gc_outbox",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("object_key", sa.String(1024), nullable=False, unique=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column(
            "next_retry_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index(
        "ix_tb_media_gc_status_retry", "tb_media_gc_outbox", ["status", "next_retry_at"]
    )


def downgrade():
    op.drop_index("ix_tb_media_gc_status_retry", table_name="tb_media_gc_outbox")
    op.drop_table("tb_media_gc_outbox")
    op.drop_index("ix_tb_audit_logs_created_at", table_name="tb_audit_logs")
    op.drop_table("tb_audit_logs")
    op.drop_index("ix_tb_play_events_user_created", table_name="tb_play_events")
    op.drop_index("ix_tb_play_events_created_song", table_name="tb_play_events")
    op.drop_table("tb_play_events")
    op.drop_index("ix_tb_comment_parent_id", table_name="tb_comment")
    op.drop_column("tb_comment", "status")
    op.drop_column("tb_comment", "parent_id")
    op.drop_index("ix_tb_song_artist_artist_id", table_name="tb_song_artist")
    op.drop_table("tb_song_artist")
    op.drop_index("ix_tb_song_album_id", table_name="tb_song")
    op.drop_column("tb_song", "album_id")
    op.drop_index("uq_tb_album_artist_title", table_name="tb_album")
    op.drop_table("tb_album")
    op.drop_index("ix_tb_playlist_owner_id", table_name="tb_playlist")
    op.drop_constraint("ck_tb_playlist_visibility", "tb_playlist", type_="check")
    op.drop_column("tb_playlist", "update_time")
    op.drop_column("tb_playlist", "create_time")
    op.drop_column("tb_playlist", "is_official")
    op.drop_column("tb_playlist", "visibility")
    op.drop_column("tb_playlist", "owner_id")
