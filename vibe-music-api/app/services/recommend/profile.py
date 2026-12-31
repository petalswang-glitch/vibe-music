"""Layer 1: Weighted, time-decayed user preference profile."""

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Favorite,
    Genre,
    ListeningHistory,
    PlayEvent,
    Playlist,
    PlaylistBinding,
    Song,
    SongArtist,
    UserDislike,
)

WEIGHT_FAVORITE = 5.0
WEIGHT_PLAYLIST = 4.0
WEIGHT_PLAY = 2.0
WEIGHT_SKIP = 1.0
WEIGHT_DISLIKE = 2.0
MAX_PLAY_EVENTS_PER_SONG = 5
MAX_SKIP_EVENTS_PER_SONG = 2
HALF_LIFE_DAYS = 21.0
PLAY_EVENT_LOOKBACK_DAYS = 90
SKIP_LOOKBACK_DAYS = 30


def _ensure_utc(value: datetime | None, fallback: datetime) -> datetime:
    if value is None:
        return fallback
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def time_decay(
    event_time: datetime | None,
    now: datetime,
    *,
    half_life_days: float = HALF_LIFE_DAYS,
) -> float:
    """Exponential decay factor in (0, 1]; halves every `half_life_days`."""
    if event_time is None or half_life_days <= 0:
        return 1.0
    ts = _ensure_utc(event_time, now)
    age_days = max(0.0, (now - ts).total_seconds() / 86400.0)
    lam = math.log(2.0) / half_life_days
    return math.exp(-lam * age_days)


@dataclass
class UserProfile:
    user_id: int
    favorite_song_ids: set[int] = field(default_factory=set)
    disliked_song_ids: set[int] = field(default_factory=set)
    skipped_song_ids: set[int] = field(default_factory=set)
    recent_played_24h: set[int] = field(default_factory=set)
    song_scores: dict[int, float] = field(default_factory=dict)
    style_weights: dict[int, float] = field(default_factory=dict)
    artist_weights: dict[int, float] = field(default_factory=dict)
    negative_style_weights: dict[int, float] = field(default_factory=dict)
    negative_artist_weights: dict[int, float] = field(default_factory=dict)

    @property
    def excluded_song_ids(self) -> set[int]:
        return self.favorite_song_ids | self.disliked_song_ids

    @property
    def has_preferences(self) -> bool:
        return bool(
            self.style_weights
            or self.artist_weights
            or self.song_scores
            or self.disliked_song_ids
            or self.negative_style_weights
            or self.negative_artist_weights
        )

    def top_style_ids(self, limit: int = 8) -> list[int]:
        ranked = sorted(self.style_weights.items(), key=lambda kv: (-kv[1], kv[0]))
        return [style_id for style_id, _ in ranked[:limit]]

    def top_artist_ids(self, limit: int = 8) -> list[int]:
        ranked = sorted(self.artist_weights.items(), key=lambda kv: (-kv[1], kv[0]))
        return [artist_id for artist_id, _ in ranked[:limit]]

    def top_seed_song_ids(self, limit: int = 12) -> list[int]:
        ranked = sorted(self.song_scores.items(), key=lambda kv: (-kv[1], kv[0]))
        return [song_id for song_id, _ in ranked[:limit]]

    def fingerprint(self) -> str:
        # Quantize weights slightly so tiny time-decay ticks do not thrash cache keys.
        payload = {
            "fav": sorted(self.favorite_song_ids),
            "disliked": sorted(self.disliked_song_ids),
            "seeds": self.top_seed_song_ids(limit=12),
            "styles": [(sid, round(w, 1)) for sid, w in sorted(self.style_weights.items())],
            "artists": [(aid, round(w, 1)) for aid, w in sorted(self.artist_weights.items())],
            "neg_s": [
                (sid, round(w, 1)) for sid, w in sorted(self.negative_style_weights.items())
            ],
            "neg_a": [
                (aid, round(w, 1)) for aid, w in sorted(self.negative_artist_weights.items())
            ],
        }
        return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


async def build_user_profile(
    session: AsyncSession,
    user_id: int,
    *,
    now: datetime | None = None,
) -> UserProfile:
    current = now or datetime.now(UTC)
    profile = UserProfile(user_id=user_id)
    cutoff_24h = current - timedelta(hours=24)
    cutoff_events = current - timedelta(days=PLAY_EVENT_LOOKBACK_DAYS)

    # 1. Explicit favorites (+5 with decay)
    fav_rows = (
        await session.execute(
            select(Favorite.song_id, Favorite.create_time).where(
                Favorite.user_id == user_id,
                Favorite.type == 0,
                Favorite.song_id.is_not(None),
            )
        )
    ).all()
    for song_id, created in fav_rows:
        profile.favorite_song_ids.add(song_id)
        score = WEIGHT_FAVORITE * time_decay(created, current)
        profile.song_scores[song_id] = profile.song_scores.get(song_id, 0.0) + score

    # 2. User-owned playlist tracks (+4 with playlist update_time decay)
    pl_rows = (
        await session.execute(
            select(PlaylistBinding.song_id, Playlist.update_time)
            .join(Playlist, Playlist.id == PlaylistBinding.playlist_id)
            .where(Playlist.owner_id == user_id)
        )
    ).all()
    for song_id, updated in pl_rows:
        score = WEIGHT_PLAYLIST * time_decay(updated, current)
        profile.song_scores[song_id] = profile.song_scores.get(song_id, 0.0) + score

    # 3. Positive play events (+2 per play, capped to prevent replay spam)
    event_rows = (
        await session.execute(
            select(PlayEvent.song_id, PlayEvent.created_at)
            .where(
                PlayEvent.user_id == user_id,
                PlayEvent.created_at >= cutoff_events,
                PlayEvent.source != "skip",
            )
            .order_by(PlayEvent.created_at.desc())
            .limit(300)
        )
    ).all()
    event_counts: dict[int, int] = {}
    for song_id, created_at in event_rows:
        ts = _ensure_utc(created_at, current)
        if ts >= cutoff_24h:
            profile.recent_played_24h.add(song_id)
        count = event_counts.get(song_id, 0)
        if count < MAX_PLAY_EVENTS_PER_SONG:
            event_counts[song_id] = count + 1
            score = WEIGHT_PLAY * time_decay(ts, current)
            profile.song_scores[song_id] = profile.song_scores.get(song_id, 0.0) + score

    # 4. Listening history fallback (covers songs recorded before PlayEvent existed)
    history_rows = (
        await session.execute(
            select(
                ListeningHistory.song_id,
                ListeningHistory.play_count,
                ListeningHistory.last_played_at,
            )
            .where(ListeningHistory.user_id == user_id)
            .order_by(ListeningHistory.last_played_at.desc())
            .limit(100)
        )
    ).all()
    for song_id, play_count, last_played in history_rows:
        ts = _ensure_utc(last_played, current)
        if ts >= cutoff_24h:
            profile.recent_played_24h.add(song_id)
        if song_id in event_counts:
            continue
        effective = min(max(int(play_count or 1), 1), MAX_PLAY_EVENTS_PER_SONG)
        score = WEIGHT_PLAY * effective * time_decay(ts, current)
        profile.song_scores[song_id] = profile.song_scores.get(song_id, 0.0) + score

    # 5. Negative signals: explicit dislikes (-2) and short-play skips (-1)
    neg_song_scores: dict[int, float] = {}
    dislike_rows = (
        await session.execute(
            select(UserDislike.song_id, UserDislike.created_at).where(
                UserDislike.user_id == user_id
            )
        )
    ).all()
    for song_id, created_at in dislike_rows:
        profile.disliked_song_ids.add(song_id)
        neg_song_scores[song_id] = (
            neg_song_scores.get(song_id, 0.0) + WEIGHT_DISLIKE * time_decay(created_at, current)
        )

    cutoff_skips = current - timedelta(days=SKIP_LOOKBACK_DAYS)
    skip_rows = (
        await session.execute(
            select(PlayEvent.song_id, PlayEvent.created_at)
            .where(
                PlayEvent.user_id == user_id,
                PlayEvent.source == "skip",
                PlayEvent.created_at >= cutoff_skips,
            )
            .order_by(PlayEvent.created_at.desc())
            .limit(100)
        )
    ).all()
    skip_counts: dict[int, int] = {}
    for song_id, created_at in skip_rows:
        profile.skipped_song_ids.add(song_id)
        cnt = skip_counts.get(song_id, 0)
        if cnt < MAX_SKIP_EVENTS_PER_SONG:
            skip_counts[song_id] = cnt + 1
            neg_song_scores[song_id] = (
                neg_song_scores.get(song_id, 0.0) + WEIGHT_SKIP * time_decay(created_at, current)
            )

    all_seed_ids = list(set(profile.song_scores.keys()) | set(neg_song_scores.keys()))
    if not all_seed_ids:
        return profile

    # Aggregate style weights from tb_genre
    genre_rows = (
        await session.execute(
            select(Genre.song_id, Genre.style_id).where(Genre.song_id.in_(all_seed_ids))
        )
    ).all()
    for song_id, style_id in genre_rows:
        pos_w = profile.song_scores.get(song_id, 0.0)
        if pos_w > 0:
            profile.style_weights[style_id] = profile.style_weights.get(style_id, 0.0) + pos_w
        neg_w = neg_song_scores.get(song_id, 0.0)
        if neg_w > 0:
            profile.negative_style_weights[style_id] = (
                profile.negative_style_weights.get(style_id, 0.0) + neg_w
            )

    # Aggregate artist weights from tb_song + tb_song_artist
    song_artists: dict[int, set[int]] = {}
    for song_id, artist_id in (
        await session.execute(select(Song.id, Song.artist_id).where(Song.id.in_(all_seed_ids)))
    ).all():
        if artist_id is not None:
            song_artists.setdefault(song_id, set()).add(artist_id)
    for song_id, artist_id in (
        await session.execute(
            select(SongArtist.song_id, SongArtist.artist_id).where(
                SongArtist.song_id.in_(all_seed_ids)
            )
        )
    ).all():
        song_artists.setdefault(song_id, set()).add(artist_id)

    for song_id, artists in song_artists.items():
        divisor = max(len(artists), 1)
        pos_w = profile.song_scores.get(song_id, 0.0)
        if pos_w > 0:
            for artist_id in artists:
                profile.artist_weights[artist_id] = (
                    profile.artist_weights.get(artist_id, 0.0) + pos_w / divisor
                )
        neg_w = neg_song_scores.get(song_id, 0.0)
        if neg_w > 0:
            for artist_id in artists:
                profile.negative_artist_weights[artist_id] = (
                    profile.negative_artist_weights.get(artist_id, 0.0) + neg_w / divisor
                )

    return profile
