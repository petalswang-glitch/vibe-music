"""Add pg_trgm extension, immutable_unaccent helper, and GIN trigram search indexes."""

from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

_INDEXES = (
    ("idx_song_name_trgm", "tb_song", "name"),
    ("idx_song_album_trgm", "tb_song", "album"),
    ("idx_artist_name_trgm", "tb_artist", "name"),
    ("idx_album_title_trgm", "tb_album", "title"),
    ("idx_playlist_title_trgm", "tb_playlist", "title"),
)


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm WITH SCHEMA public")
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.immutable_unaccent(text)
        RETURNS text
        LANGUAGE sql
        IMMUTABLE PARALLEL SAFE STRICT AS
        $func$
            SELECT lower(public.unaccent('public.unaccent', $1 COLLATE "C")) COLLATE "C"
        $func$;
        """
    )
    for index_name, table_name, column_name in _INDEXES:
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {index_name} ON {table_name} "
            f'USING gin (public.immutable_unaccent({column_name} COLLATE "C") gin_trgm_ops)'
        )


def downgrade():
    for index_name, _, _ in reversed(_INDEXES):
        op.execute(f"DROP INDEX IF EXISTS {index_name}")
    op.execute("DROP FUNCTION IF EXISTS public.immutable_unaccent(text)")
