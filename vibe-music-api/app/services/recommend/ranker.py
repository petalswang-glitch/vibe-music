"""Layer 3 & 4: Multi-signal scoring, soft artist diversification, and exploration slots."""

import math
from dataclasses import dataclass
from datetime import date

from app.services.recommend.profile import UserProfile

# Configurable scoring weights (normalized per-signal in [0, 1])
W_STYLE = 0.35
W_ARTIST = 0.20
W_ITEMCF = 0.25
W_HOT = 0.12
W_FRESHNESS = 0.08
PENALTY_RECENT_24H = 0.25
PENALTY_EXPOSED = 0.20
PENALTY_SKIPPED = 0.25
PENALTY_NEGATIVE_PREF = 0.20
BONUS_PLAYABLE_AUDIO = 0.05


@dataclass
class ScoredCandidate:
    song_id: int
    artist_id: int | None
    score: float
    is_exploration: bool
    row: dict


def _freshness_score(release_time: date | None, today: date) -> float:
    if release_time is None:
        return 0.2
    age_days = max(0, (today - release_time).days)
    # 1.0 for brand-new tracks, decaying gently over ~2 years.
    return math.exp(-age_days / 730.0)


def score_candidates(
    rows: list[dict],
    *,
    profile: UserProfile | None,
    song_styles: dict[int, set[int]],
    song_artists: dict[int, set[int]],
    hot_counts: dict[int, int],
    exposed_ids: set[int],
    cf_scores: dict[int, float] | None = None,
    today: date | None = None,
) -> tuple[list[ScoredCandidate], list[ScoredCandidate]]:
    """Score candidates and split into (personalized_ranked, exploration_ranked)."""
    ref_day = today or date.today()
    max_style = max(profile.style_weights.values()) if (profile and profile.style_weights) else 0.0
    max_artist = (
        max(profile.artist_weights.values()) if (profile and profile.artist_weights) else 0.0
    )
    max_cf = max(cf_scores.values()) if cf_scores else 0.0
    max_hot = max(hot_counts.values()) if hot_counts else 0
    recent_24h = profile.recent_played_24h if profile else set()
    skipped_ids = profile.skipped_song_ids if profile else set()
    neg_style_max = (
        max(profile.negative_style_weights.values())
        if (profile and profile.negative_style_weights)
        else 0.0
    )
    neg_style_denom = max(max_style, neg_style_max, 2.0)
    neg_artist_denom = max(
        max_artist,
        max(profile.negative_artist_weights.values())
        if (profile and profile.negative_artist_weights)
        else 0.0,
        2.0,
    )

    personalized: list[ScoredCandidate] = []
    exploration: list[ScoredCandidate] = []

    for row in rows:
        sid = row["song_id"]
        styles = song_styles.get(sid, set())
        artists = song_artists.get(sid, set())
        primary_artist = row.get("artist_id")
        if primary_artist is not None:
            artists = artists | {primary_artist}

        style_norm = 0.0
        if profile and max_style > 0 and styles:
            matched_style = max((profile.style_weights.get(st, 0.0) for st in styles), default=0.0)
            style_norm = matched_style / max_style

        artist_norm = 0.0
        if profile and max_artist > 0 and artists:
            matched_artist = max(
                (profile.artist_weights.get(aid, 0.0) for aid in artists), default=0.0
            )
            artist_norm = matched_artist / max_artist

        cf_norm = (cf_scores.get(sid, 0.0) / max_cf) if (cf_scores and max_cf > 0) else 0.0
        hot_norm = (
            math.log1p(hot_counts.get(sid, 0)) / math.log1p(max_hot) if max_hot > 0 else 0.0
        )
        fresh = _freshness_score(row.get("release_time"), ref_day)

        total = (
            W_STYLE * style_norm
            + W_ARTIST * artist_norm
            + W_ITEMCF * cf_norm
            + W_HOT * hot_norm
            + W_FRESHNESS * fresh
        )
        if row.get("has_audio"):
            total += BONUS_PLAYABLE_AUDIO
        if sid in recent_24h:
            total -= PENALTY_RECENT_24H
        if sid in exposed_ids:
            total -= PENALTY_EXPOSED
        if sid in skipped_ids:
            total -= PENALTY_SKIPPED
        if profile and (profile.negative_style_weights or profile.negative_artist_weights):
            neg_s = max((profile.negative_style_weights.get(st, 0.0) for st in styles), default=0.0)
            neg_a = max(
                (profile.negative_artist_weights.get(aid, 0.0) for aid in artists), default=0.0
            )
            neg_norm = min(1.0, max(neg_s / neg_style_denom, neg_a / neg_artist_denom))
            if neg_norm > 0:
                total -= PENALTY_NEGATIVE_PREF * neg_norm

        is_personal_match = (style_norm > 0.0) or (artist_norm > 0.0) or (cf_norm > 0.0)
        candidate = ScoredCandidate(
            song_id=sid,
            artist_id=primary_artist,
            score=round(total, 6),
            is_exploration=bool(profile and profile.has_preferences and not is_personal_match),
            row=row,
        )
        if candidate.is_exploration:
            exploration.append(candidate)
        else:
            personalized.append(candidate)

    personalized.sort(key=lambda c: (-c.score, -c.song_id))
    exploration.sort(key=lambda c: (-c.score, -c.song_id))
    return personalized, exploration


def _pick_diversified(
    pool: list[ScoredCandidate],
    target_count: int,
    *,
    chosen_ids: set[int],
    artist_counts: dict[int, int],
    last_artist: int | None,
    max_per_artist: int,
) -> tuple[list[ScoredCandidate], int | None]:
    selected: list[ScoredCandidate] = []
    deferred: list[ScoredCandidate] = []

    # Pass 1: enforce both per-artist cap and no back-to-back same artist.
    for item in pool:
        if len(selected) >= target_count:
            break
        if item.song_id in chosen_ids:
            continue
        aid = item.artist_id
        if aid is not None and (
            artist_counts.get(aid, 0) >= max_per_artist or aid == last_artist
        ):
            deferred.append(item)
            continue
        selected.append(item)
        chosen_ids.add(item.song_id)
        if aid is not None:
            artist_counts[aid] = artist_counts.get(aid, 0) + 1
            last_artist = aid

    # Pass 2: soft fallback if catalogue has few distinct artists.
    if len(selected) < target_count:
        remaining = list(deferred)
        while remaining and len(selected) < target_count:
            pick_idx = next(
                (i for i, it in enumerate(remaining) if it.artist_id != last_artist),
                0,
            )
            item = remaining.pop(pick_idx)
            if item.song_id in chosen_ids:
                continue
            selected.append(item)
            chosen_ids.add(item.song_id)
            if item.artist_id is not None:
                artist_counts[item.artist_id] = artist_counts.get(item.artist_id, 0) + 1
                last_artist = item.artist_id

    return selected, last_artist


def diversify_and_select(
    personalized: list[ScoredCandidate],
    exploration: list[ScoredCandidate],
    *,
    limit: int = 20,
    max_per_artist: int = 2,
    explore_slots: int = 3,
) -> list[dict]:
    """Combine personalized and exploration candidates with soft artist diversification."""
    if limit <= 0:
        return []

    chosen_ids: set[int] = set()
    artist_counts: dict[int, int] = {}
    last_artist: int | None = None

    # Only reserve exploration slots when both personalized and exploration have candidates.
    reserved_explore = min(explore_slots, len(exploration)) if (personalized and exploration) else 0
    main_target = max(0, limit - reserved_explore)

    main_picked, last_artist = _pick_diversified(
        personalized,
        main_target,
        chosen_ids=chosen_ids,
        artist_counts=artist_counts,
        last_artist=last_artist,
        max_per_artist=max_per_artist,
    )

    explore_target = limit - len(main_picked)
    explore_picked, last_artist = _pick_diversified(
        exploration,
        explore_target,
        chosen_ids=chosen_ids,
        artist_counts=artist_counts,
        last_artist=last_artist,
        max_per_artist=max_per_artist,
    )

    # Interleave exploration items gently after the top 5 so core picks stay on-taste.
    combined = list(main_picked)
    if explore_picked:
        step = max(2, len(combined) // (len(explore_picked) + 1))
        insert_pos = min(len(combined), max(5, step))
        for item in explore_picked:
            combined.insert(min(insert_pos, len(combined)), item)
            insert_pos += step + 1

    # Final safety top-up from personalized if exploration could not fill remaining slots.
    if len(combined) < limit:
        extra, _ = _pick_diversified(
            personalized,
            limit - len(combined),
            chosen_ids=chosen_ids,
            artist_counts=artist_counts,
            last_artist=last_artist,
            max_per_artist=max_per_artist,
        )
        combined.extend(extra)

    return [item.row for item in combined[:limit]]
