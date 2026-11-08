"""Preview/import a local MP3 collection into PostgreSQL and private MinIO storage."""

import argparse
import asyncio
import hashlib
import io
import json
import math
import re
import time
from collections import Counter
from datetime import date
from pathlib import Path

from minio import Minio
from minio.error import S3Error
from mutagen.flac import FLAC
from mutagen.id3 import ID3, ID3NoHeaderError
from mutagen.mp3 import MP3, HeaderNotFoundError
from PIL import Image
from sqlalchemy import func, select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.models import Artist, Banner, Genre, Playlist, Song, Style, User
from app.repositories.catalogue import equivalent
from app.services.admin_artist import lock_names
from app.services.avatar import normalize_image

IMPORT_LOCK = 846203711
UNKNOWN_DATE = None
UUID_PREFIX = re.compile(r"^[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}-")


def digest_file(path, offset=0):
    with path.open("rb") as stream:
        stream.seek(offset)
        return hashlib.file_digest(stream, "sha256").hexdigest()


def tag_text(tags, name):
    frame = tags.get(name) if tags else None
    return str(frame.text[0]).strip() if frame is not None and frame.text else ""


def release_date(value):
    """Use available year/month/day; report missing/invalid dates explicitly."""
    match = re.match(r"^(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", value)
    if match:
        try:
            return date(int(match[1]), int(match[2] or 1), int(match[3] or 1))
        except ValueError:
            pass
    return UNKNOWN_DATE


def read_track(path):
    offset = 0
    extension, content_type = "mp3", "audio/mpeg"
    try:
        audio = MP3(path)
        tags = audio.tags
    except HeaderNotFoundError:
        audio = FLAC(path)
        extension, content_type = "flac", "audio/flac"
        try:
            tags = ID3(path)
            offset = tags.size
        except ID3NoHeaderError:
            tags = None
    if not math.isfinite(audio.info.length) or audio.info.length <= 0:
        raise ValueError("invalid MP3 duration")
    fallback = UUID_PREFIX.sub("", path.stem)
    fallback_artist, separator, fallback_title = fallback.partition(" - ")
    title = tag_text(tags, "TIT2") or (fallback_title if separator else fallback)
    artist = tag_text(tags, "TPE1") or (fallback_artist if separator else "未知歌手")
    album = tag_text(tags, "TALB") or "未知专辑"
    styles = list(dict.fromkeys(
        item.strip() for item in tag_text(tags, "TCON").split(",") if item.strip()
    ))
    for value, maximum in ((title, 255), (artist, 100), (album, 255)):
        if not value or len(value) > maximum:
            raise ValueError("metadata outside database field limits")
    if any(len(style) > 50 for style in styles) or len(",".join(styles)) > 255:
        raise ValueError("genre outside database field limits")
    warnings = []
    released = release_date(tag_text(tags, "TDRC") or tag_text(tags, "TYER"))
    if released == UNKNOWN_DATE:
        warnings.append("发行日期缺失或无效：保存为空，页面显示未知")
    for name, field in (("TIT2", "歌名"), ("TPE1", "歌手"), ("TALB", "专辑")):
        if not tag_text(tags, name):
            warnings.append(f"{field}标签缺失：使用文件名或未知占位")
    cover = None
    images = tags.getall("APIC") if tags else []
    images.sort(key=lambda image: image.type != 3)
    for image in images:
        try:
            cover = normalize_image(image.data, label="内嵌封面")
            break
        except Exception:
            warnings.append("一个内嵌封面无效，尝试其他封面")
    if not cover:
        warnings.append("没有可用内嵌封面，保留空封面")
    if extension != path.suffix.lower().lstrip("."):
        warnings.append("扩展名与内容不符：按 FLAC 上传，去掉前置 ID3 标签")
    return {
        "title": title, "artist": artist, "album": album,
        "release_date": released.isoformat() if released else None, "styles": styles,
        "duration": f"{audio.info.length:.3f}", "warnings": warnings,
        "extension": extension, "content_type": content_type, "audio_offset": offset,
    }, cover


def save_report(path, report):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for attempt in range(6):
        try:
            temporary.replace(path)
            break
        except PermissionError:
            # Windows indexers/antivirus can briefly hold an existing report open.
            if attempt == 5:
                raise
            time.sleep(0.1 * (attempt + 1))


def put_file(store, bucket, key, path, sha, content_type, offset=0):
    try:
        current = store.stat_object(bucket, key)
    except S3Error as error:
        if error.code not in {"NoSuchKey", "NoSuchObject"}:
            raise
    else:
        if current.size == path.stat().st_size - offset and current.metadata.get(
            "x-amz-meta-sha256"
        ) == sha:
            return False
        raise ValueError("existing object differs; refusing overwrite")
    with path.open("rb") as stream:
        stream.seek(offset)
        store.put_object(bucket, key, stream, path.stat().st_size - offset,
                         content_type=content_type, metadata={"sha256": sha})
    return True


async def link_asset(session, key):
    linked = 0
    for model, key_column, url_column in (
        (Artist, Artist.avatar_key, "avatar"),
        (Playlist, Playlist.cover_key, "cover_url"),
        (Banner, Banner.banner_key, "banner_url"),
        (User, User.avatar_key, "user_avatar"),
        (Song, Song.cover_key, "cover_url"),
    ):
        rows = (await session.scalars(select(model).where(
            key_column == key
        ).with_for_update())).all()
        for row in rows:
            setattr(row, url_column, f"/media/{key}")
            linked += 1
    return linked


def put_cover(store, bucket, data):
    sha = hashlib.sha256(data).hexdigest()
    key = f"songCovers/import/{sha}.png"
    # Same content hash always has the same bytes; no unrelated object is overwritten.
    try:
        current = store.stat_object(bucket, key)
    except S3Error as error:
        if error.code not in {"NoSuchKey", "NoSuchObject"}:
            raise
    else:
        if current.size != len(data) or current.metadata.get("x-amz-meta-sha256") != sha:
            raise ValueError("existing cover differs; refusing overwrite")
        return key
    store.put_object(bucket, key, io.BytesIO(data), len(data),
                     content_type="image/png", metadata={"sha256": sha})
    return key


async def insert_track(session, metadata, key, cover_key):
    # Share the administrator's artist-name lock; schema has no unique artist name.
    await lock_names(session)
    existing = (await session.scalars(select(Song).where(Song.audio_key == key))).all()
    if existing:
        return "skipped", existing[0].id
    artists = (await session.scalars(
        select(Artist).where(equivalent(Artist.name, metadata["artist"]))
    )).all()
    if len(artists) > 1:
        raise ValueError("ambiguous existing artist")
    artist = artists[0] if artists else Artist(name=metadata["artist"])
    if not artists:
        session.add(artist)
        await session.flush()
    duplicate = await session.scalar(select(Song.id).where(
        Song.artist_id == artist.id,
        equivalent(Song.name, metadata["title"]),
        equivalent(Song.album, metadata["album"]),
    ))
    if duplicate:
        return "conflict", duplicate
    row = Song(
        artist_id=artist.id, name=metadata["title"], album=metadata["album"],
        release_time=(date.fromisoformat(metadata["release_date"])
                      if metadata["release_date"] else None),
        duration=metadata["duration"], style=",".join(metadata["styles"]) or None,
        audio_key=key, audio_url=f"/media/{key}", cover_key=cover_key,
        cover_url=f"/media/{cover_key}" if cover_key else None,
    )
    session.add(row)
    await session.flush()
    linked = set()
    for name in metadata["styles"]:
        style = await session.scalar(select(Style).where(equivalent(Style.name, name)))
        if style is None:
            style = Style(name=name)
            session.add(style)
            await session.flush()
        if style.id not in linked:
            session.add(Genre(song_id=row.id, style_id=style.id))
            linked.add(style.id)
    return "created", row.id


async def run(args):
    root = args.source.resolve()
    paths = sorted((root / "songs").glob("*.mp3"))
    if not paths:
        raise ValueError("source must contain songs/*.mp3")
    if args.limit:
        paths = paths[:args.limit]
    report = {"source": str(root), "mode": "apply" if args.apply else "preview",
              "complete": False, "tracks": [], "assets": [], "counts": {}}
    settings = get_settings()
    engine = None
    lock_connection = None
    store = None
    try:
        if args.apply:
            url = make_url(settings.database_url)
            if settings.app_env != "development" or url.host not in {"127.0.0.1", "localhost"}:
                raise ValueError("apply requires a local development database")
            if settings.minio_endpoint.split(":")[0] not in {"127.0.0.1", "localhost"}:
                raise ValueError("apply requires local MinIO")
            engine = create_async_engine(settings.database_url, connect_args={"timeout": 5})
            factory = async_sessionmaker(engine, expire_on_commit=False)
            lock_connection = await engine.connect()
            acquired = await lock_connection.scalar(select(func.pg_try_advisory_lock(IMPORT_LOCK)))
            await lock_connection.commit()
            if not acquired:
                raise ValueError("another dataset import is running")
            store = Minio(settings.minio_endpoint, access_key=settings.minio_access_key,
                          secret_key=settings.minio_secret_key, secure=settings.minio_secure,
                          region=settings.minio_region)
            if not await asyncio.to_thread(store.bucket_exists, settings.minio_bucket):
                raise ValueError("run app.bootstrap first to create the private bucket")
        for index, path in enumerate(paths, 1):
            item = {"file": str(path.relative_to(root))}
            try:
                metadata, cover = await asyncio.to_thread(read_track, path)
                sha = await asyncio.to_thread(digest_file, path, metadata["audio_offset"])
                key = f"songs/import/{sha}.{metadata['extension']}"
                item.update(metadata, sha256=sha, audio_key=key, has_cover=cover is not None)
                if args.apply:
                    # Check metadata conflicts before uploading large objects. The transaction
                    # serializes importer/admin artist creation until this track commits.
                    async with factory() as session, session.begin():
                        status, song_id = await insert_track(session, metadata, key, None)
                        if status != "conflict":
                            await asyncio.to_thread(put_file, store, settings.minio_bucket,
                                                    key, path, sha, metadata["content_type"],
                                                    metadata["audio_offset"])
                            row = await session.get(Song, song_id)
                            if cover and (status == "created" or not row.cover_key):
                                cover_key = await asyncio.to_thread(
                                    put_cover, store, settings.minio_bucket, cover
                                )
                                row.cover_key, row.cover_url = cover_key, f"/media/{cover_key}"
                        item.update(status=status, song_id=song_id)
                else:
                    item["status"] = "preview"
            except Exception as error:
                # Error classes avoid leaking connection strings/credentials or SQL parameters.
                item.update(status="failed", stage="track", error=type(error).__name__)
            report["tracks"].append(item)
            report["counts"] = dict(Counter(row["status"] for row in report["tracks"]))
            save_report(args.report, report)
            if index % 10 == 0 or index == len(paths):
                print(f"Tracks {index}/{len(paths)}: {report['counts']}", flush=True)
        if args.archive_assets:
            for folder in ("artists", "banners", "playlists", "songCovers", "users"):
                for path in sorted((root / folder).glob("*")):
                    if not path.is_file():
                        continue
                    item = {"file": str(path.relative_to(root))}
                    try:
                        with Image.open(path) as image:
                            content_type = Image.MIME.get(image.format, "application/octet-stream")
                        sha = await asyncio.to_thread(digest_file, path)
                        key = path.relative_to(root).as_posix()
                        if args.apply:
                            uploaded = await asyncio.to_thread(put_file, store,
                                settings.minio_bucket, key, path, sha, content_type)
                            item["status"] = "uploaded" if uploaded else "skipped"
                            async with factory() as session, session.begin():
                                item["linked_records"] = await link_asset(session, key)
                        else:
                            item["status"] = "preview"
                        item.update(object_key=key, sha256=sha,
                                    note="仅按现有 object key 精确关联；未匹配图片只存储")
                    except Exception as error:
                        item.update(status="failed", stage="asset", error=type(error).__name__)
                    report["assets"].append(item)
                    save_report(args.report, report)
            print(f"Assets: {dict(Counter(row['status'] for row in report['assets']))}", flush=True)
        report["complete"] = True
        save_report(args.report, report)
        failures = sum(row["status"] in {"failed", "conflict"}
                       for row in report["tracks"] + report["assets"])
        return 1 if failures else 0
    finally:
        if lock_connection is not None:
            # Closing the physical session releases the session-level advisory lock.
            await lock_connection.invalidate()
            await lock_connection.close()
        if engine is not None:
            await engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path,
                        help="Directory containing songs/, artists/, etc.")
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--apply", action="store_true", help="Write local DB and MinIO")
    parser.add_argument("--archive-assets", action="store_true",
                        help="Upload images and restore exact existing object-key associations")
    parser.add_argument("--limit", type=int)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    raise SystemExit(asyncio.run(run(args)))


if __name__ == "__main__":
    main()
