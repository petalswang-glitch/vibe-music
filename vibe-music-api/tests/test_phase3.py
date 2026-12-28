"""Phase 3 tests: user playlists, albums/credits, comment replies, charts, audit, signing, GC."""

import io
from datetime import datetime

from sqlalchemy import select
from test_account import account as account
from test_account import bearer, login
from test_admin import admin as admin
from test_admin import login as admin_login
from test_favorite import catalogue as catalogue
from test_favorite import other_identity

from app.models import Album, AuditLog, MediaGcOutbox, SongArtist
from app.services.media_signing import sign_media_key, verify_media_signature
from app.worker.media_gc import enqueue_gc_keys, process_gc_batch


async def test_user_playlist_crud_visibility_tracks_and_reorder(account, catalogue):
    token = await login(account)
    _, other_token = await other_identity(account)
    client = account["client"]
    first_id, second_id = catalogue["songs"][0].id, catalogue["songs"][1].id

    created = await client.post(
        "/v1/playlists",
        headers=bearer(token),
        json={"title": "My Private Mix", "introduction": "Late night", "visibility": "private"},
    )
    assert created.status_code == 200 and created.json()["code"] == 0
    pid = created.json()["data"]["playlistId"]

    # Private playlist must NOT appear in public list or be readable by another user.
    public_list = (
        await client.post("/playlist/getAllPlaylists", json={"pageNum": 1, "pageSize": 50})
    ).json()["data"]["items"] or []
    assert all(item["playlistId"] != pid for item in public_list)
    assert (
        await client.get(f"/playlist/getPlaylistDetail/{pid}", headers=bearer(other_token))
    ).json()["data"] is None
    assert (await client.get(f"/playlist/getPlaylistDetail/{pid}")).json()["data"] is None
    assert (
        await client.patch(
            f"/v1/playlists/{pid}", headers=bearer(other_token), json={"title": "Hacked"}
        )
    ).status_code == 403

    # Owner adds two tracks, rejects duplicate, and reorders them.
    assert (
        await client.post(
            f"/v1/playlists/{pid}/tracks", headers=bearer(token), json={"songId": first_id}
        )
    ).json()["code"] == 0
    assert (
        await client.post(
            f"/v1/playlists/{pid}/tracks", headers=bearer(token), json={"songId": first_id}
        )
    ).json()["code"] == 1
    assert (
        await client.post(
            f"/v1/playlists/{pid}/tracks", headers=bearer(token), json={"songId": second_id}
        )
    ).json()["code"] == 0
    assert (
        await client.patch(
            f"/v1/playlists/{pid}/tracks/order",
            headers=bearer(token),
            json={"songIds": [second_id, first_id]},
        )
    ).json()["code"] == 0

    detail = (
        await client.get(f"/playlist/getPlaylistDetail/{pid}", headers=bearer(token))
    ).json()["data"]
    assert [s["songId"] for s in detail["songs"]] == [second_id, first_id]

    # Mine list shows songCount=2; delete removes it cleanly.
    mine = (await client.get("/v1/playlists/mine", headers=bearer(token))).json()["data"]
    assert any(p["playlistId"] == pid and p["songCount"] == 2 for p in mine)
    assert (
        await client.delete(f"/v1/playlists/{pid}/tracks/{second_id}", headers=bearer(token))
    ).json()["code"] == 0
    assert (await client.delete(f"/v1/playlists/{pid}", headers=bearer(token))).json()["code"] == 0


async def test_albums_credits_and_comment_cursor_replies(account, catalogue):
    token = await login(account)
    client, session = account["client"], account["session"]
    song = catalogue["songs"][0]
    artist = catalogue["artist"]

    album = Album(artist_id=artist.id, title="Normalized Album", release_date=song.release_time)
    session.add(album)
    await session.flush()
    song.album_id = album.id
    session.add(SongArtist(song_id=song.id, artist_id=artist.id, role="primary", position=1))
    await session.flush()

    albums = (await client.get("/v1/albums", params={"keyword": "Normalized"})).json()["data"]
    assert albums["total"] == 1 and albums["items"][0]["albumId"] == album.id
    detail = (await client.get(f"/v1/albums/{album.id}")).json()["data"]
    assert any(s["songId"] == song.id for s in detail["songs"])
    credits = (await client.get(f"/v1/songs/{song.id}/credits")).json()["data"]
    assert credits["album"]["albumId"] == album.id
    assert credits["artists"][0]["role"] == "primary"

    # Two top-level comments and one reply; nested reply beyond depth 2 is rejected.
    await client.post(
        "/comment/addSongComment",
        headers=bearer(token),
        json={"songId": song.id, "content": "Parent 1"},
    )
    await client.post(
        "/comment/addSongComment",
        headers=bearer(token),
        json={"songId": song.id, "content": "Parent 2"},
    )
    page1 = (
        await client.get(
            "/v1/comments",
            params={"targetType": "song", "targetId": song.id, "limit": 1},
            headers=bearer(token),
        )
    ).json()["data"]
    assert len(page1["items"]) == 1 and page1["nextCursor"] is not None
    parent_id = page1["items"][0]["commentId"]

    reply_res = await client.post(
        "/comment/addSongComment",
        headers=bearer(token),
        json={"songId": song.id, "content": "First reply", "parentId": parent_id},
    )
    assert reply_res.json()["code"] == 0
    with_replies = (
        await client.get(
            "/v1/comments",
            params={"targetType": "song", "targetId": song.id, "limit": 5},
        )
    ).json()["data"]["items"]
    parent_item = next(item for item in with_replies if item["commentId"] == parent_id)
    assert len(parent_item["replies"]) == 1
    reply_id = parent_item["replies"][0]["commentId"]

    # Third-level reply must be rejected cleanly.
    nested = await client.post(
        "/comment/addSongComment",
        headers=bearer(token),
        json={"songId": song.id, "content": "Too deep", "parentId": reply_id},
    )
    assert nested.json()["code"] == 1


async def test_play_events_charts_and_admin_audit_logs(account, admin, catalogue):
    user_token = await login(account)
    adm_token = await admin_login(account, admin)
    client, session = account["client"], account["session"]
    song = catalogue["songs"][0]
    song.audio_key = f"songs/chart-{song.id}.mp3"
    await session.flush()

    assert (
        await client.post(f"/song/{song.id}/listen", headers=bearer(user_token))
    ).json()["code"] == 0
    charts = (await client.get("/v1/songs/charts", params={"window": "7d"})).json()["data"]
    assert charts["items"][0]["songId"] == song.id
    assert charts["items"][0]["playCount"] == 1
    assert charts["items"][0]["rank"] == 1

    # Admin song creation logs an audit record readable only by admins.
    assert (await client.get("/admin/auditLogs")).status_code == 401
    await client.post(
        "/admin/addSong",
        headers=bearer(adm_token),
        json={"artistId": catalogue["artist"].id, "songName": "Audited Track", "album": "A"},
    )
    logs = (await client.get("/admin/auditLogs", headers=bearer(adm_token))).json()["data"]
    assert logs["total"] >= 1
    assert any(
        item["action"] == "song.add" and item["detail"] == "Audited Track"
        for item in logs["items"]
    )
    assert await session.scalar(select(AuditLog.id).limit(1)) is not None


async def test_media_signing_presign_audio_and_gc_outbox(account, admin, catalogue):
    adm_token = await admin_login(account, admin)
    client, session = account["client"], account["session"]
    settings = account["app"].state.settings
    secret = account["app"].state.auth_secret

    exp, sig = sign_media_key("songs/1/demo.mp3", settings, secret, ttl_seconds=60, now=1000)
    assert verify_media_signature("songs/1/demo.mp3", str(exp), sig, settings, secret, now=1010)
    assert not verify_media_signature("songs/1/demo.mp3", str(exp), sig, settings, secret, now=1061)
    assert not verify_media_signature(
        "songs/2/other.mp3", str(exp), sig, settings, secret, now=1010
    )

    # Signed audio guard rejects unsigned requests when enabled.
    account["app"].state.settings = settings.model_copy(update={"media_signed_audio_enabled": True})
    try:
        assert (await client.get("/media/songs/1/demo.mp3")).status_code == 403
        stream_res = await client.get(f"/song/{catalogue['songs'][0].id}/stream-url")
        # catalogue song without audio_key returns 404
        assert stream_res.status_code == 404
    finally:
        account["app"].state.settings = settings

    # Presign PUT URL & confirmAudio upload flow against real MinIO.
    song = catalogue["songs"][0]
    presign = await client.post(
        f"/admin/songs/{song.id}/presignAudio",
        headers=bearer(adm_token),
        json={"filename": "track.mp3"},
    )
    assert presign.status_code == 200
    key = presign.json()["data"]["objectKey"]
    assert key.startswith(f"songs/{song.id}/")
    account["app"].state.media_store.put_object(
        settings.minio_bucket, key, io.BytesIO(b"ID3demo"), 7, content_type="audio/mpeg"
    )
    confirm = await client.post(
        f"/admin/songs/{song.id}/confirmAudio",
        headers=bearer(adm_token),
        json={"objectKey": key, "duration": "12.50"},
    )
    assert confirm.json()["code"] == 0
    await session.refresh(song)
    assert song.audio_key == key and song.duration_ms == 12500

    # Download URL requires authentication and returns a presigned URL.
    assert (await client.get(f"/song/{song.id}/download-url")).status_code == 401
    user_token = await login(account)
    dl = await client.get(f"/song/{song.id}/download-url", headers=bearer(user_token))
    assert dl.status_code == 200 and "X-Amz-Signature" in dl.json()["data"]["url"]

    # Outbox GC skips still-referenced keys and deletes unreferenced keys.
    orphan = f"songs/orphan-{song.id}.mp3"
    await enqueue_gc_keys(session, [key, orphan])
    removed = []

    class FakeStore:
        def remove_object(self, bucket, obj_key):
            removed.append((bucket, obj_key))

    stats = await process_gc_batch(session, FakeStore(), settings.minio_bucket)
    assert stats["skipped_referenced"] >= 1
    assert stats["deleted"] >= 1
    assert (settings.minio_bucket, orphan) in removed
    assert all(obj != key for _, obj in removed)
    row = await session.scalar(select(MediaGcOutbox).where(MediaGcOutbox.object_key == orphan))
    assert row.status == "done" and isinstance(row.updated_at, datetime)
