"""Add Phase 2 constraints, comment likes, playlist position, duration_ms, and UTC timestamps."""

import sqlalchemy as sa

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TIMESTAMPTZ_COLUMNS = (
    ("tb_user", "create_time"),
    ("tb_user", "update_time"),
    ("tb_user_favorite", "create_time"),
    ("tb_comment", "create_time"),
    ("tb_feedback", "create_time"),
    ("tb_user_agent_config", "update_time"),
)


def upgrade():
    # 1. Deduplicate any legacy favorite rows before adding partial unique indexes.
    op.execute(
        """
        DELETE FROM tb_user_favorite a
        USING tb_user_favorite b
        WHERE a.id > b.id
          AND a.user_id = b.user_id
          AND a.type = b.type
          AND (
            (a.type = 0 AND a.song_id = b.song_id)
            OR (a.type = 1 AND a.playlist_id = b.playlist_id)
          )
        """
    )
    op.execute("UPDATE tb_comment SET like_count = 0 WHERE like_count < 0")

    # 2. Enforce mutually exclusive polymorphic targets and non-negative likes.
    op.create_check_constraint(
        "ck_tb_user_favorite_target",
        "tb_user_favorite",
        "(type = 0 AND song_id IS NOT NULL AND playlist_id IS NULL) OR "
        "(type = 1 AND playlist_id IS NOT NULL AND song_id IS NULL)",
    )
    op.create_index(
        "uq_tb_user_favorite_user_song",
        "tb_user_favorite",
        ["user_id", "song_id"],
        unique=True,
        postgresql_where=sa.text("type = 0"),
    )
    op.create_index(
        "uq_tb_user_favorite_user_playlist",
        "tb_user_favorite",
        ["user_id", "playlist_id"],
        unique=True,
        postgresql_where=sa.text("type = 1"),
    )
    op.create_check_constraint(
        "ck_tb_comment_target",
        "tb_comment",
        "(type = 0 AND song_id IS NOT NULL AND playlist_id IS NULL) OR "
        "(type = 1 AND playlist_id IS NOT NULL AND song_id IS NULL)",
    )
    op.create_check_constraint(
        "ck_tb_comment_like_non_negative",
        "tb_comment",
        "like_count IS NULL OR like_count >= 0",
    )

    # 3. Track per-user comment likes to prevent duplicate or negative votes.
    op.create_table(
        "tb_comment_like",
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "comment_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_comment.id", ondelete="CASCADE", onupdate="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "create_time",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_tb_comment_like_comment_id", "tb_comment_like", ["comment_id"])

    # 4. Add explicit playlist track ordering.
    op.add_column(
        "tb_playlist_binding",
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
    )
    op.execute(
        """
        WITH ranked AS (
            SELECT playlist_id, song_id,
                   ROW_NUMBER() OVER (PARTITION BY playlist_id ORDER BY song_id) AS pos
            FROM tb_playlist_binding
        )
        UPDATE tb_playlist_binding pb
        SET position = ranked.pos
        FROM ranked
        WHERE pb.playlist_id = ranked.playlist_id AND pb.song_id = ranked.song_id
        """
    )

    # 5. Add numeric millisecond duration alongside legacy duration string.
    op.add_column("tb_song", sa.Column("duration_ms", sa.Integer(), nullable=True))
    op.execute(
        r"""
        UPDATE tb_song
        SET duration_ms = ROUND(duration::numeric * 1000)::integer
        WHERE duration IS NOT NULL
          AND btrim(duration) ~ '^\d+(\.\d+)?$'
          AND duration::numeric > 0
          AND duration::numeric <= 2147483
        """
    )

    # 6. Standardize naive timestamps to UTC timestamptz.
    for table, column in TIMESTAMPTZ_COLUMNS:
        op.execute(
            f'ALTER TABLE "{table}" ALTER COLUMN "{column}" '
            f'TYPE TIMESTAMPTZ USING "{column}" AT TIME ZONE \'UTC\''
        )


def downgrade():
    for table, column in reversed(TIMESTAMPTZ_COLUMNS):
        op.execute(
            f'ALTER TABLE "{table}" ALTER COLUMN "{column}" '
            f'TYPE TIMESTAMP WITHOUT TIME ZONE USING "{column}" AT TIME ZONE \'UTC\''
        )
    op.drop_column("tb_song", "duration_ms")
    op.drop_column("tb_playlist_binding", "position")
    op.drop_index("ix_tb_comment_like_comment_id", table_name="tb_comment_like")
    op.drop_table("tb_comment_like")
    op.drop_constraint("ck_tb_comment_like_non_negative", "tb_comment", type_="check")
    op.drop_constraint("ck_tb_comment_target", "tb_comment", type_="check")
    op.drop_index("uq_tb_user_favorite_user_playlist", table_name="tb_user_favorite")
    op.drop_index("uq_tb_user_favorite_user_song", table_name="tb_user_favorite")
    op.drop_constraint("ck_tb_user_favorite_target", "tb_user_favorite", type_="check")
