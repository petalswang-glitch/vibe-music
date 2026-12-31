-- Vibe Music PostgreSQL 16 EXPLAIN (ANALYZE, BUFFERS) Showcase Audit
-- Run via:
--   docker exec -i vibe-music-dev-postgres-1 psql -U vibe -d vibe_music < vibe-music-api/scripts/explain_audit.sql

\echo '=== 1. pg_trgm GIN Index: Fuzzy / Substring Song Search ==='
SET enable_seqscan = off;
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, name FROM tb_song
WHERE public.immutable_unaccent(name COLLATE "C") LIKE '%love%';

\echo '=== 2. pg_trgm GIN Index: Pinyin Initials Search ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, name, name_pinyin, name_initials FROM tb_song
WHERE public.immutable_unaccent(name_initials COLLATE "C") LIKE '%qt%';

\echo '=== 3. Composite Index: Listening History Ordered Scan ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT song_id, play_count, last_played_at
FROM tb_listening_history
WHERE user_id = 1
ORDER BY last_played_at DESC, song_id DESC
LIMIT 20;

\echo '=== 4. Cursor Pagination vs Deep OFFSET ==='
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, content FROM tb_comment
WHERE type = 0 AND song_id = 1 AND parent_id IS NULL AND id < 5000
ORDER BY id DESC LIMIT 20;
SET enable_seqscan = on;
