"""Short-lived HMAC signatures for controlled audio media paths."""

import hashlib
import hmac
import time
from urllib.parse import urlencode


def _signing_key(settings, fallback_secret: str) -> bytes:
    configured = getattr(settings, "media_sign_secret", None)
    if configured is not None:
        return configured.get_secret_value().encode()
    return hmac.new(
        fallback_secret.encode(), b"vibe-music:media-sign:v1", hashlib.sha256
    ).digest()


def sign_media_key(
    key: str,
    settings,
    fallback_secret: str,
    *,
    ttl_seconds: int | None = None,
    now: int | None = None,
) -> tuple[int, str]:
    ttl = ttl_seconds if ttl_seconds is not None else settings.media_url_ttl_seconds
    exp = (int(time.time()) if now is None else int(now)) + max(1, ttl)
    payload = f"{key}:{exp}".encode()
    sig = hmac.new(_signing_key(settings, fallback_secret), payload, hashlib.sha256).hexdigest()
    return exp, sig


def signed_media_url(
    key: str, settings, fallback_secret: str, *, ttl_seconds: int | None = None
) -> str:
    exp, sig = sign_media_key(key, settings, fallback_secret, ttl_seconds=ttl_seconds)
    return f"/media/{key}?{urlencode({'exp': exp, 'sig': sig})}"


def verify_media_signature(
    key: str,
    exp_raw: str | None,
    sig: str | None,
    settings,
    fallback_secret: str,
    *,
    now: int | None = None,
) -> bool:
    if not exp_raw or not sig or not exp_raw.isascii() or not exp_raw.isdigit():
        return False
    exp = int(exp_raw)
    current = int(time.time()) if now is None else int(now)
    if exp < current:
        return False
    payload = f"{key}:{exp}".encode()
    expected = hmac.new(
        _signing_key(settings, fallback_secret), payload, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, sig.lower())
