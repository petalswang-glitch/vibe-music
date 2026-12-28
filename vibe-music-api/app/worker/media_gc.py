"""Outbox-backed garbage-collection worker for unreferenced MinIO objects.

Run standalone with:
    uv run --locked python -m app.worker.media_gc --once
"""

import argparse
import asyncio
import logging
from datetime import UTC, datetime, timedelta

from minio import Minio
from sqlalchemy import select, union_all
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.models import Album, Artist, Banner, MediaGcOutbox, Playlist, Song, User

logger = logging.getLogger(__name__)
MAX_GC_ATTEMPTS = 8


async def enqueue_gc_keys(session, keys) -> int:
    candidates = sorted({key for key in keys if key})
    if not candidates:
        return 0
    now = datetime.now(UTC)
    for key in candidates:
        stmt = (
            insert(MediaGcOutbox)
            .values(
                object_key=key,
                attempts=0,
                status="pending",
                next_retry_at=now,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=[MediaGcOutbox.object_key],
                set_={"status": "pending", "next_retry_at": now, "updated_at": now},
            )
        )
        await session.execute(stmt)
    await session.commit()
    return len(candidates)


async def _still_referenced(session, key: str) -> bool:
    columns = (
        Artist.avatar_key,
        Album.cover_key,
        Song.cover_key,
        Song.audio_key,
        Playlist.cover_key,
        Banner.banner_key,
        User.avatar_key,
    )
    found = await session.scalar(
        union_all(*[select(column).where(column == key) for column in columns]).limit(1)
    )
    return found is not None


async def process_gc_batch(session, store, bucket: str, *, limit: int = 50) -> dict[str, int]:
    now = datetime.now(UTC)
    rows = (
        await session.scalars(
            select(MediaGcOutbox)
            .where(MediaGcOutbox.status == "pending", MediaGcOutbox.next_retry_at <= now)
            .order_by(MediaGcOutbox.next_retry_at, MediaGcOutbox.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    ).all()
    stats = {"processed": 0, "deleted": 0, "skipped_referenced": 0, "failed": 0}
    for row in rows:
        stats["processed"] += 1
        if await _still_referenced(session, row.object_key):
            row.status = "skipped"
            row.last_error = None
            row.updated_at = now
            stats["skipped_referenced"] += 1
            continue
        try:
            await run_in_threadpool(store.remove_object, bucket, row.object_key)
            row.status = "done"
            row.last_error = None
            row.updated_at = now
            stats["deleted"] += 1
        except Exception as error:
            row.attempts += 1
            row.last_error = f"{type(error).__name__}: {error}"[:500]
            row.updated_at = now
            if row.attempts >= MAX_GC_ATTEMPTS:
                row.status = "dead"
            else:
                delay_seconds = min(3600, 30 * (2 ** (row.attempts - 1)))
                row.next_retry_at = now + timedelta(seconds=delay_seconds)
            stats["failed"] += 1
            logger.warning("Media GC failed for %s (%s)", row.object_key, row.last_error)
    await session.commit()
    return stats


async def run_once() -> dict[str, int]:
    settings = get_settings()
    engine = create_async_engine(settings.database_url)
    store = Minio(
        settings.minio_endpoint,
        access_key=settings.minio_access_key,
        secret_key=settings.minio_secret_key,
        secure=settings.minio_secure,
        region=settings.minio_region,
    )
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            return await process_gc_batch(session, store, settings.minio_bucket)
    finally:
        await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="Process one batch and exit")
    args = parser.parse_args()
    if args.once:
        print(asyncio.run(run_once()))


if __name__ == "__main__":
    main()
