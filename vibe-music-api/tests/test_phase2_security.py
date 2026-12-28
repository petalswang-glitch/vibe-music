"""Phase 2 integrity constraints, trusted proxy parsing, OTP secret, and cookie refresh."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from pydantic import SecretStr
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from test_account import PASSWORD
from test_account import account as account
from test_favorite import catalogue as catalogue

from app.core.limits import peer
from app.models import Comment, Favorite, PlaylistBinding
from app.services.auth import ACCESS_COOKIE, REFRESH_COOKIE, code_digest
from app.services.catalogue import playlist_detail


async def test_database_constraints_reject_duplicates_mismatched_targets_and_negative_likes(
    account, catalogue
):
    session = account["session"]
    user_id = account["user"].id
    song_id = catalogue["songs"][0].id
    playlist_id = catalogue["playlist"].id
    now = datetime.now(UTC)

    session.add(Favorite(user_id=user_id, type=0, song_id=song_id, create_time=now))
    await session.flush()

    # Duplicate favorite song must fail at the database level.
    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            session.add(Favorite(user_id=user_id, type=0, song_id=song_id, create_time=now))
            await session.flush()

    # Mutually exclusive target violation must fail for both favorites and comments.
    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            session.add(
                Favorite(
                    user_id=user_id,
                    type=0,
                    song_id=song_id,
                    playlist_id=playlist_id,
                    create_time=now,
                )
            )
            await session.flush()

    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            session.add(
                Comment(
                    user_id=user_id,
                    type=1,
                    song_id=song_id,
                    playlist_id=None,
                    content="bad target",
                    create_time=now,
                    like_count=0,
                )
            )
            await session.flush()

    with pytest.raises(IntegrityError):
        async with session.begin_nested():
            session.add(
                Comment(
                    user_id=user_id,
                    type=0,
                    song_id=song_id,
                    content="negative",
                    create_time=now,
                    like_count=-1,
                )
            )
            await session.flush()


async def test_playlist_detail_orders_songs_by_position(account, catalogue):
    session = account["session"]
    playlist_id = catalogue["playlist"].id
    first, second = catalogue["songs"][0], catalogue["songs"][1]
    session.add(PlaylistBinding(playlist_id=playlist_id, song_id=second.id, position=1))
    await session.execute(
        update(PlaylistBinding)
        .where(PlaylistBinding.playlist_id == playlist_id, PlaylistBinding.song_id == first.id)
        .values(position=2)
    )
    await session.flush()
    detail = (await playlist_detail(session, playlist_id)).data
    assert [s.song_id for s in detail.songs] == [second.id, first.id]


def test_trusted_proxies_parse_rightmost_untrusted_ip_and_ignore_untrusted_senders():
    def req(direct_ip, xff, trusted):
        return SimpleNamespace(
            client=SimpleNamespace(host=direct_ip),
            headers={"x-forwarded-for": xff} if xff else {},
            app=SimpleNamespace(
                state=SimpleNamespace(settings=SimpleNamespace(trusted_proxies=trusted))
            ),
        )

    assert peer(req("198.51.100.5", "203.0.113.9", [])) == "198.51.100.5"
    assert peer(req("198.51.100.5", "203.0.113.9", ["10.0.0.0/8"])) == "198.51.100.5"
    # Spoofed leftmost IP cannot beat the real hop added by the trusted proxy.
    assert (
        peer(req("10.0.0.2", "1.1.1.1, 203.0.113.42, 10.0.0.5", ["10.0.0.0/8"]))
        == "203.0.113.42"
    )


def test_otp_hmac_secret_is_domain_separated_from_jwt_secret(account):
    req = SimpleNamespace(app=account["app"])
    derived = code_digest(req, "alice@example.com", "123456")
    # Setting a dedicated OTP secret must produce a distinct digest.
    original = req.app.state.settings
    req.app.state.settings = original.model_copy(
        update={"otp_hmac_secret": SecretStr("another-dedicated-otp-secret-at-least-32-chars")}
    )
    try:
        dedicated = code_digest(req, "alice@example.com", "123456")
    finally:
        req.app.state.settings = original
    assert derived != dedicated


async def test_httponly_cookie_login_refresh_rotation_reuse_revocation_and_logout(account):
    client = account["client"]
    login_res = await client.post(
        "/user/login", json={"email": account["email"], "password": PASSWORD}
    )
    assert login_res.status_code == 200 and login_res.json()["code"] == 0
    assert ACCESS_COOKIE in login_res.cookies
    assert REFRESH_COOKIE in login_res.cookies
    old_refresh = login_res.cookies[REFRESH_COOKIE]

    # Cookie alone authenticates protected routes without Authorization header.
    assert (await client.get("/user/getUserInfo")).status_code == 200

    # Refresh rotates both cookies atomically.
    refreshed = await client.post("/user/refresh")
    assert refreshed.status_code == 200 and refreshed.json()["code"] == 0
    new_refresh = refreshed.cookies[REFRESH_COOKIE]
    assert new_refresh != old_refresh

    # Replaying the already-used refresh token must fail AND revoke the family.
    client.cookies.set(REFRESH_COOKIE, old_refresh)
    assert (await client.post("/user/refresh")).status_code == 401
    client.cookies.set(REFRESH_COOKIE, new_refresh)
    assert (await client.post("/user/refresh")).status_code == 401

    # Logout clears auth cookies.
    logout_res = await client.post("/user/logout")
    assert logout_res.status_code == 200
    assert "max-age=0" in logout_res.headers.get("set-cookie", "").lower() or (
        ACCESS_COOKIE not in client.cookies
    )
