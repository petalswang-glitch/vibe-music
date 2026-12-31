"""Add tb_song_similarity table for ItemCF collaborative filtering recommendations."""

import sqlalchemy as sa

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tb_song_similarity",
        sa.Column(
            "song_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "similar_song_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_song.id", ondelete="CASCADE", onupdate="CASCADE"),
            primary_key=True,
        ),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("co_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("song_id <> similar_song_id", name="ck_song_similarity_not_self"),
        sa.CheckConstraint("score > 0 AND score <= 1", name="ck_song_similarity_score_range"),
        sa.CheckConstraint("co_count >= 1", name="ck_song_similarity_co_count_positive"),
    )
    op.create_index(
        "ix_song_similarity_song_score",
        "tb_song_similarity",
        ["song_id", "score"],
    )


def downgrade():
    op.drop_index("ix_song_similarity_song_score", table_name="tb_song_similarity")
    op.drop_table("tb_song_similarity")
