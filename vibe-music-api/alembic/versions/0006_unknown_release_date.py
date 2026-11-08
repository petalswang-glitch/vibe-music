"""Allow unknown song release dates without inventing a calendar date."""

import sqlalchemy as sa

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("tb_song", "release_time", existing_type=sa.Date(), nullable=True)


def downgrade():
    # Legacy schema cannot represent unknown dates. Preserve rows with its old sentinel.
    op.execute("UPDATE tb_song SET release_time = DATE '1970-01-01' WHERE release_time IS NULL")
    op.alter_column("tb_song", "release_time", existing_type=sa.Date(), nullable=False)
