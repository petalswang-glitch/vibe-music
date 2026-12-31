"""Public facade for the multi-layer music & playlist recommendation engine."""

from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.recommend.profile import build_user_profile
from app.services.recommend.recall import (
    EXPOSED_TTL,
    POOL_SIZE,
    POOL_TTL,
    pool_key,
    recall_personal_candidate_ids,
    recommend_playlists,
    recommend_songs,
)

__all__ = [
    "EXPOSED_TTL",
    "POOL_SIZE",
    "POOL_TTL",
    "build_user_profile",
    "playlists",
    "pool_key",
    "recall_personal_candidate_ids",
    "songs",
]


async def songs(session: AsyncSession, user_id: int | None, redis: Redis | None) -> list[dict]:
    return await recommend_songs(session, user_id, redis)


async def playlists(session: AsyncSession, user_id: int | None) -> list[dict]:
    return await recommend_playlists(session, user_id)
