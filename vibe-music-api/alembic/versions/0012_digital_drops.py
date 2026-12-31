"""Add tb_digital_drops and tb_drop_orders for high-concurrency limited vinyl drops."""

import sqlalchemy as sa

from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tb_digital_drops",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "album_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_album.id", ondelete="SET NULL", onupdate="CASCADE"),
            nullable=True,
        ),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("subtitle", sa.String(255), nullable=True),
        sa.Column("cover_url", sa.String(255), nullable=True),
        sa.Column("total_stock", sa.Integer(), nullable=False),
        sa.Column("remaining_stock", sa.Integer(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.CheckConstraint("total_stock >= 0", name="ck_tb_digital_drops_total_non_neg"),
        sa.CheckConstraint("remaining_stock >= 0", name="ck_tb_digital_drops_rem_non_neg"),
        sa.CheckConstraint("remaining_stock <= total_stock", name="ck_tb_digital_drops_bounds"),
    )

    op.create_table(
        "tb_drop_orders",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("order_no", sa.String(64), nullable=False, unique=True),
        sa.Column(
            "drop_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_digital_drops.id", ondelete="CASCADE", onupdate="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("tb_user.id", ondelete="CASCADE", onupdate="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="confirmed"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.UniqueConstraint("drop_id", "user_id", name="uq_tb_drop_orders_drop_user"),
    )
    op.create_index("ix_tb_drop_orders_user_created", "tb_drop_orders", ["user_id", "created_at"])


def downgrade():
    op.drop_index("ix_tb_drop_orders_user_created", table_name="tb_drop_orders")
    op.drop_table("tb_drop_orders")
    op.drop_table("tb_digital_drops")
