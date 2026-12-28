import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import aiosmtplib
import jwt
from fastapi import HTTPException, Request, Response
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import BusinessError, credential_version
from app.models import User

ACCESS_COOKIE = "vibe_access"
REFRESH_COOKIE = "vibe_refresh"

CONSUME_REFRESH = """
local raw = redis.call('GET', KEYS[1])
if not raw then return 'MISSING' end
if redis.call('EXISTS', KEYS[2]) == 1 then return 'REVOKED' end
local ok, data = pcall(cjson.decode, raw)
if not ok then return 'INVALID' end
if data['used'] then
  redis.call('SET', KEYS[2], '1', 'EX', ARGV[1])
  redis.call('DEL', KEYS[1])
  return 'REUSED'
end
data['used'] = true
local ttl = redis.call('TTL', KEYS[1])
if ttl < 1 then ttl = tonumber(ARGV[1]) end
redis.call('SET', KEYS[1], cjson.encode(data), 'EX', ttl)
return raw
"""

CONSUME_CODE = """
local current = redis.call('GET', KEYS[1])
if not current then return 0 end
if current ~= ARGV[1] then
  local count = redis.call('INCR', KEYS[2])
  if count == 1 then redis.call('EXPIRE', KEYS[2], 300) end
  if count >= 5 then redis.call('DEL', KEYS[1]) end
  return 0
end
redis.call('DEL', KEYS[1], KEYS[2])
return 1
"""


def email_key(email: str) -> str:
    return hashlib.sha256(email.lower().encode()).hexdigest()


def _otp_key(request: Request) -> bytes:
    configured = request.app.state.settings.otp_hmac_secret
    if configured is not None:
        return configured.get_secret_value().encode()
    # Domain-separate OTP HMAC from JWT signing when no dedicated secret is configured.
    return hmac.new(
        request.app.state.auth_secret.encode(),
        b"vibe-music:otp-hmac-key:v1",
        hashlib.sha256,
    ).digest()


def code_digest(request: Request, email: str, code: str) -> str:
    return hmac.new(
        _otp_key(request), f"{email.lower()}:{code}".encode(), hashlib.sha256
    ).hexdigest()


def session_key(user_id: int, jti: str) -> str:
    return f"auth:session:ROLE_USER:{user_id}:{jti}"


def refresh_key(jti: str) -> str:
    return f"auth:refresh:v1:{jti}"


def refresh_family_revoked_key(family_id: str) -> str:
    return f"auth:refresh-revoked:v1:{family_id}"


def cookie_is_secure(request: Request) -> bool:
    settings = request.app.state.settings
    if settings.cookie_secure is not None:
        return settings.cookie_secure
    return settings.app_env != "development"


async def send_code(request: Request, email: str):
    redis = request.app.state.redis
    key = email_key(email)
    if not await redis.set(f"auth:cooldown:{key}", "1", nx=True, ex=60):
        raise HTTPException(429, "请60秒后再获取验证码")
    code = "".join(
        secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789")
        for _ in range(6)
    )
    config = request.app.state.settings
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = (
        config.smtp_from,
        email,
        "【Vibe Music】验证码",
    )
    message.set_content(f"您的验证码为：{code}\n有效期5分钟，请勿转发。")
    try:
        await aiosmtplib.send(
            message,
            hostname=config.smtp_host,
            port=config.smtp_port,
            username=config.smtp_username,
            password=config.smtp_password.get_secret_value() if config.smtp_password else None,
            start_tls=config.smtp_start_tls,
            use_tls=config.smtp_use_tls,
            timeout=10,
        )
    except (aiosmtplib.SMTPException, OSError):
        await redis.delete(f"auth:cooldown:{key}")
        raise BusinessError("邮件发送失败") from None
    async with redis.pipeline(transaction=True) as pipe:
        pipe.set(f"auth:code:{key}", code_digest(request, email, code), ex=300)
        pipe.delete(f"auth:attempts:{key}")
        await pipe.execute()


async def consume_code(request: Request, email: str, code: str):
    key = email_key(email)
    matched = await request.app.state.redis.eval(
        CONSUME_CODE,
        2,
        f"auth:code:{key}",
        f"auth:attempts:{key}",
        code_digest(request, email, code),
    )
    if not matched:
        raise BusinessError("验证码无效")


async def issue_token(request: Request, user: User) -> str:
    now = datetime.now(UTC)
    ttl = request.app.state.settings.auth_token_seconds
    jti = secrets.token_urlsafe(24)
    payload = {
        "iat": now,
        "exp": now + timedelta(seconds=ttl),
        "jti": jti,
        "claims": {
            "role": "ROLE_USER",
            "userId": user.id,
            "username": user.username,
            "email": user.email,
        },
    }
    token = jwt.encode(payload, request.app.state.auth_secret, algorithm="HS256")
    await request.app.state.redis.set(
        session_key(user.id, jti), credential_version(user.password), ex=ttl
    )
    return token


def set_auth_cookies(
    response: Response, request: Request, access_token: str, refresh_token: str
) -> None:
    settings = request.app.state.settings
    secure = cookie_is_secure(request)
    response.set_cookie(
        ACCESS_COOKIE,
        access_token,
        max_age=settings.auth_token_seconds,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )
    response.set_cookie(
        REFRESH_COOKIE,
        refresh_token,
        max_age=settings.refresh_token_seconds,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
    )


def clear_auth_cookies(response: Response, request: Request) -> None:
    secure = cookie_is_secure(request)
    for name in (ACCESS_COOKIE, REFRESH_COOKIE):
        response.delete_cookie(name, httponly=True, samesite="lax", secure=secure, path="/")


async def issue_refresh_token(
    request: Request, user: User, *, family_id: str | None = None
) -> str:
    ttl = request.app.state.settings.refresh_token_seconds
    jti = secrets.token_urlsafe(32)
    family = family_id or secrets.token_urlsafe(16)
    record = {
        "userId": user.id,
        "familyId": family,
        "credVer": credential_version(user.password),
        "used": False,
    }
    await request.app.state.redis.set(refresh_key(jti), json.dumps(record), ex=ttl)
    return f"{family}.{jti}"


async def revoke_refresh_cookie(request: Request) -> None:
    raw = request.cookies.get(REFRESH_COOKIE)
    if not raw or "." not in raw:
        return
    family, jti = raw.split(".", 1)
    ttl = request.app.state.settings.refresh_token_seconds
    try:
        async with request.app.state.redis.pipeline(transaction=True) as pipe:
            pipe.delete(refresh_key(jti))
            pipe.set(refresh_family_revoked_key(family), "1", ex=ttl)
            await pipe.execute()
    except RedisError:
        pass


async def rotate_refresh_token(
    request: Request, session: AsyncSession
) -> tuple[User, str, str]:
    raw = request.cookies.get(REFRESH_COOKIE, "")
    if not raw or "." not in raw:
        raise HTTPException(401, "会话过期，请重新登录")
    family, jti = raw.split(".", 1)
    if not family or not jti:
        raise HTTPException(401, "会话过期，请重新登录")
    ttl = request.app.state.settings.refresh_token_seconds
    try:
        outcome = await request.app.state.redis.eval(
            CONSUME_REFRESH,
            2,
            refresh_key(jti),
            refresh_family_revoked_key(family),
            ttl,
        )
    except RedisError:
        raise HTTPException(503, "会话服务暂时不可用") from None
    text = outcome.decode() if isinstance(outcome, bytes) else str(outcome)
    if text in {"MISSING", "REVOKED", "INVALID", "REUSED"}:
        raise HTTPException(401, "会话过期，请重新登录")
    try:
        data = json.loads(text)
        user_id = data["userId"]
        cred_ver = data["credVer"]
        stored_family = data["familyId"]
        if type(user_id) is not int or user_id < 1 or stored_family != family:
            raise ValueError("invalid refresh record")
    except (ValueError, TypeError, KeyError):
        raise HTTPException(401, "会话过期，请重新登录") from None
    user = await session.scalar(select(User).where(User.id == user_id))
    if not user or cred_ver != credential_version(user.password):
        raise HTTPException(401, "会话过期，请重新登录")
    if user.status != 0:
        raise HTTPException(403, "账号被锁定")
    access_token = await issue_token(request, user)
    new_refresh = await issue_refresh_token(request, user, family_id=family)
    return user, access_token, new_refresh


def _extract_token(request: Request) -> str:
    value = request.headers.get("authorization", "")
    if value:
        return value[7:] if value.lower().startswith("bearer ") else value
    return request.cookies.get(ACCESS_COOKIE, "")


async def authenticate(request: Request, session: AsyncSession) -> tuple[User, str]:
    token = _extract_token(request)
    if not token:
        raise HTTPException(401, "未登录，请先登录")
    try:
        payload = jwt.decode(
            token,
            request.app.state.auth_secret,
            algorithms=["HS256"],
            options={"require": ["exp", "iat", "jti", "claims"]},
        )
        claims = payload["claims"]
        if claims["role"] != "ROLE_USER":
            raise HTTPException(403, "您没有权限访问此资源")
        user_id, jti = claims["userId"], payload["jti"]
        if type(user_id) is not int or user_id < 1 or not isinstance(jti, str):
            raise ValueError("invalid identity")
    except (jwt.InvalidTokenError, ValueError, TypeError, KeyError):
        raise HTTPException(401, "会话过期，请重新登录") from None
    try:
        version = await request.app.state.redis.get(session_key(user_id, jti))
    except RedisError:
        raise HTTPException(503, "会话服务暂时不可用") from None
    user = await session.scalar(select(User).where(User.id == user_id))
    if not user or not version or version.decode() != credential_version(user.password):
        raise HTTPException(401, "会话过期，请重新登录")
    if user.status != 0:
        raise HTTPException(403, "账号被锁定")
    return user, jti


async def optional_user_id(request: Request, session: AsyncSession) -> int | None:
    if not request.headers.get("authorization") and not request.cookies.get(ACCESS_COOKIE):
        return None
    try:
        user, _ = await authenticate(request, session)
        return user.id
    except HTTPException as error:
        if error.status_code in (401, 403):
            return None
        raise


async def locked_user(request: Request, session: AsyncSession) -> User:
    identity, _ = await authenticate(request, session)
    user = await session.scalar(
        select(User)
        .where(User.id == identity.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise HTTPException(401, "会话过期，请重新登录")
    await authenticate(request, session)
    return user
