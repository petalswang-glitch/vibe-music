"""Add Chinese pinyin/initials columns, lyric GIN index, and tb_user_dislike table."""

import sqlalchemy as sa

from alembic import op
from app.services.pinyin_utils import build_pinyin_fields

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

_TRGM_INDEXES = (
    ("idx_song_pinyin_trgm", "tb_song", "name_pinyin", "name_pinyin IS NOT NULL"),
    ("idx_song_initials_trgm", "tb_song", "name_initials", "name_initials IS NOT NULL"),
    ("idx_artist_pinyin_trgm", "tb_artist", "name_pinyin", "name_pinyin IS NOT NULL"),
    ("idx_artist_initials_trgm", "tb_artist", "name_initials", "name_initials IS NOT NULL"),
    ("idx_song_lyric_trgm", "tb_song", "lyric", "lyric IS NOT NULL"),
)


def upgrade():
    op.add_column("tb_artist", sa.Column("name_pinyin", sa.String(512), nullable=True))
    op.add_column("tb_artist", sa.Column("name_initials", sa.String(128), nullable=True))
    op.add_column("tb_song", sa.Column("name_pinyin", sa.String(512), nullable=True))
    op.add_column("tb_song", sa.Column("name_initials", sa.String(128), nullable=True))

    conn = op.get_bind()
    for table in ("tb_artist", "tb_song"):
        rows = conn.execute(sa.text(f"SELECT id, name FROM {table}")).fetchall()
        for row_id, name in rows:
            pinyin, initials = build_pinyin_fields(name)
            conn.execute(
                sa.text(
                    f"UPDATE {table} SET name_pinyin = :p, name_initials = :i WHERE id = :id"
                ),
                {"p": pinyin, "i": initials, "id": row_id},
            )

    for index_name, table_name, column_name, predicate in _TRGM_INDEXES:
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {index_name} ON {table_name} "
            f'USING gin (public.immutable_unaccent({column_name} COLLATE "C") gin_trgm_ops) '
            f"WHERE {predicate}"
        )

    op.create_table(
        "tb_user_dislike",
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "song_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"),
            primary_key=True,
        ),
        sa.Column("reason", sa.String(64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_tb_user_dislike_user_created", "tb_user_dislike", ["user_id", "created_at"])


def downgrade():
    op.drop_index("ix_tb_user_dislike_user_created", table_name="tb_user_dislike")
    op.drop_table("tb_user_dislike")
    for index_name, _, _, _ in reversed(_TRGM_INDEXES):
        op.execute(f"DROP INDEX IF EXISTS {index_name}")
    op.drop_column("tb_song", "name_initials")
    op.drop_column("tb_song", "name_pinyin")
    op.drop_column("tb_artist", "name_initials")
    op.drop_column("tb_artist", "name_pinyin")
