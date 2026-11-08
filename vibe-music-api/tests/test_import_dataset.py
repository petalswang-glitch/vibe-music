import io
from datetime import date
from types import SimpleNamespace

import pytest
from minio.error import S3Error
from mutagen.id3 import APIC, ID3, TALB, TIT2, TPE1
from PIL import Image
from sqlalchemy import func, select

from app.import_dataset import (
    UNKNOWN_DATE,
    digest_file,
    insert_track,
    link_asset,
    put_file,
    read_track,
    release_date,
)
from app.models import Artist, Song


def test_tags_and_cover_are_used_instead_of_uuid_filename(tmp_path):
    path = tmp_path / "00000000-0000-0000-0000-000000000000-Wrong - Filename.mp3"
    path.write_bytes((b"\xff\xfb\x90\x00" + bytes(413)) * 100)
    picture = io.BytesIO()
    Image.new("RGB", (8, 8)).save(picture, "PNG")
    tags = ID3()
    for frame in (TIT2(text=["真实歌名"]), TPE1(text=["真实歌手"]), TALB(text=["专辑"]),
                  APIC(mime="image/png", type=3, data=picture.getvalue())):
        tags.add(frame)
    tags.save(path)
    metadata, cover = read_track(path)
    assert (metadata["title"], metadata["artist"], metadata["album"]) == (
        "真实歌名", "真实歌手", "专辑"
    )
    assert metadata["release_date"] is None
    assert metadata["warnings"]
    assert float(metadata["duration"]) > 0
    assert Image.open(io.BytesIO(cover)).format == "PNG"


def test_filename_fallback_and_missing_cover(tmp_path):
    path = tmp_path / "00000000-0000-0000-0000-000000000000-歌手 - 歌曲.mp3"
    path.write_bytes((b"\xff\xfb\x90\x00" + bytes(413)) * 100)
    metadata, cover = read_track(path)
    assert (metadata["artist"], metadata["title"]) == ("歌手", "歌曲")
    assert metadata["album"] == "未知专辑"
    assert cover is None


def test_mislabeled_flac_strips_id3_and_keeps_metadata(tmp_path):
    path = tmp_path / "wrong.mp3"
    stream_info = (4096).to_bytes(2, "big") * 2 + bytes(6)
    packed = (44100 << 44) | (1 << 41) | (15 << 36) | 88200
    stream_info += packed.to_bytes(8, "big") + bytes(16)
    payload = b"fLaC\x80\x00\x00\x22" + stream_info
    path.write_bytes(payload)
    tags = ID3()
    tags.add(TIT2(text=["真实 FLAC"]))
    tags.add(TPE1(text=["歌手"]))
    tags.save(path)
    metadata, _ = read_track(path)
    assert metadata["extension"] == "flac"
    assert metadata["content_type"] == "audio/flac"
    assert metadata["title"] == "真实 FLAC"
    assert metadata["audio_offset"] > 0
    assert float(metadata["duration"]) == 2
    import hashlib
    assert digest_file(path, metadata["audio_offset"]) == hashlib.sha256(payload).hexdigest()


@pytest.mark.parametrize("value,expected", [
    ("2020", date(2020, 1, 1)), ("2020-05", date(2020, 5, 1)),
    ("2020-05-02", date(2020, 5, 2)), ("", UNKNOWN_DATE),
    ("2020-99-99", UNKNOWN_DATE),
])
def test_partial_dates_are_explicit(value, expected):
    assert release_date(value) == expected


def test_object_retry_does_not_reupload_or_overwrite(tmp_path):
    path = tmp_path / "audio.mp3"
    path.write_bytes(b"test audio")
    sha = digest_file(path)
    class Store:
        def stat_object(self, *_):
            return SimpleNamespace(size=10, metadata={"x-amz-meta-sha256": sha})

        def fput_object(self, *_args, **_kwargs):
            pytest.fail("same object must not be uploaded again")

    assert put_file(Store(), "bucket", "key", path, sha, "audio/mpeg") is False
    path.write_bytes(b"different")
    with pytest.raises(ValueError, match="refusing overwrite"):
        put_file(Store(), "bucket", "key", path, digest_file(path), "audio/mpeg")


def test_upload_missing_object_propagates_bucket_errors(tmp_path):
    path = tmp_path / "audio.mp3"
    path.write_bytes(b"audio")
    class Store:
        def stat_object(self, *_):
            raise S3Error(code="AccessDenied", message="denied", resource="",
                          request_id="", host_id="", response=None)

    with pytest.raises(S3Error):
        put_file(Store(), "bucket", "key", path, digest_file(path), "audio/mpeg")


def test_flac_upload_uses_audio_payload_not_id3(tmp_path):
    path = tmp_path / "mislabeled.mp3"
    path.write_bytes(b"ID3-header" + b"fLaC-payload")
    received = {}
    class Store:
        def stat_object(self, *_):
            raise S3Error(code="NoSuchKey", message="missing", resource="",
                          request_id="", host_id="", response=None)

        def put_object(self, bucket, key, stream, length, **kwargs):
            received.update(data=stream.read(), length=length, **kwargs)

    assert put_file(Store(), "bucket", "key", path, digest_file(path, 10),
                    "audio/flac", 10)
    assert received["data"] == b"fLaC-payload"
    assert received["length"] == len(b"fLaC-payload")
    assert received["content_type"] == "audio/flac"


@pytest.mark.integration
async def test_assets_only_link_exact_existing_keys_and_repeat(database_session):
    session = database_session
    exact = Artist(name="Exact Asset Artist", avatar_key="artists/exact",
                   avatar="http://old/exact")
    other = Artist(name="Other Asset Artist", avatar_key="artists/other",
                   avatar="http://old/other")
    session.add_all([exact, other])
    await session.flush()
    assert await link_asset(session, "artists/exact") == 1
    assert exact.avatar == "/media/artists/exact"
    assert other.avatar == "http://old/other"
    assert await link_asset(session, "artists/missing") == 0
    assert await link_asset(session, "artists/exact") == 1


@pytest.mark.integration
async def test_failed_upload_transaction_leaves_no_song(database_session):
    session = database_session
    metadata = {"title": "Rollback Song", "artist": "Rollback Artist",
                "album": "Rollback Album", "release_date": "2020-01-01",
                "duration": "2.000", "styles": []}
    with pytest.raises(OSError):
        async with session.begin_nested():
            await insert_track(session, metadata, "songs/import/rollback.mp3", None)
            raise OSError("synthetic upload failure")
    assert await session.scalar(select(Song.id).where(
        Song.audio_key == "songs/import/rollback.mp3"
    )) is None


@pytest.mark.integration
async def test_database_idempotence_and_conflict_preserve_existing(database_session):
    session = database_session
    metadata = {"title": "Import Test Song", "artist": "Import Test Artist",
                "album": "Import Test Album", "release_date": "2020-01-01",
                "duration": "2.000", "styles": ["Import Test Style"]}
    first, song_id = await insert_track(session, metadata, "songs/import/a.mp3", None)
    await session.commit()
    assert first == "created"
    assert await insert_track(session, metadata, "songs/import/a.mp3", None) == (
        "skipped", song_id
    )
    assert await insert_track(session, metadata, "songs/import/b.mp3", None) == (
        "conflict", song_id
    )
    assert await session.scalar(select(func.count()).select_from(Song).where(
        Song.audio_key == "songs/import/a.mp3"
    )) == 1
    assert await session.scalar(select(func.count()).select_from(Artist).where(
        Artist.name == metadata["artist"]
    )) == 1
