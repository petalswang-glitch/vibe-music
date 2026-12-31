"""Pure query normalization, tokenization, and 4D search scoring helpers."""

import math
import re
import unicodedata
from datetime import date

from app.services.recommend.profile import UserProfile

W_PERSONAL_BOOST = 12.0
W_HOT_BOOST = 8.0
W_AUDIO_BOOST = 3.0
MAX_QUERY_LENGTH = 80
MAX_TOKENS = 6

_SPACE_RE = re.compile(r"\s+")


def normalize_text(value: str | None) -> str:
    """Fold accents, lowercase, and collapse whitespace for consistent matching."""
    if not value:
        return ""
    decomposed = unicodedata.normalize("NFKD", value)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _SPACE_RE.sub(" ", stripped).strip().lower()


def tokenize_query(raw: str | None) -> list[str]:
    norm = normalize_text(raw)[:MAX_QUERY_LENGTH]
    if not norm:
        return []
    tokens: list[str] = []
    seen: set[str] = set()
    for part in norm.split(" "):
        if part and part not in seen:
            tokens.append(part)
            seen.add(part)
            if len(tokens) >= MAX_TOKENS:
                break
    return tokens


def escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def compute_text_score(
    query_norm: str,
    tokens: list[str],
    *,
    title: str,
    artist_names: list[str],
    album: str = "",
    style_names: list[str] | None = None,
    title_pinyin: str | None = None,
    title_initials: str | None = None,
    artist_pinyins: list[str] | None = None,
    artist_initials: list[str] | None = None,
    lyric_matched: bool = False,
    trgm_sim: float = 0.0,
) -> float:
    """Relevance-first text score [0, 100]: exact > prefix > multi > pinyin > sub > lyric."""
    title_norm = normalize_text(title)
    artists_norm = [normalize_text(a) for a in artist_names if a]
    album_norm = normalize_text(album)
    styles_norm = [normalize_text(s) for s in (style_names or ()) if s]
    t_py = normalize_text(title_pinyin)
    t_init = normalize_text(title_initials)
    a_pys = [normalize_text(p) for p in (artist_pinyins or ()) if p]
    a_inits = [normalize_text(i) for i in (artist_initials or ()) if i]
    compact_q = query_norm.replace(" ", "")

    if not query_norm:
        return 0.0
    if title_norm == query_norm:
        return 100.0
    if any(a == query_norm for a in artists_norm):
        return 92.0
    if title_norm.startswith(query_norm):
        return 84.0
    if any(a.startswith(query_norm) for a in artists_norm):
        return 78.0

    if len(tokens) >= 2:
        combined_core = " ".join([title_norm, *artists_norm, t_py, t_init, *a_pys, *a_inits])
        combined_all = " ".join([combined_core, album_norm, *styles_norm])
        if all(tok in combined_core for tok in tokens):
            bonus = 6.0 if any(title_norm.startswith(tok) for tok in tokens) else 0.0
            return 74.0 + bonus
        if all(tok in combined_all for tok in tokens):
            return 66.0

    if compact_q and (
        t_py == compact_q
        or t_init == compact_q
        or any(p == compact_q for p in a_pys)
        or any(i == compact_q for i in a_inits)
    ):
        return 62.0

    if query_norm in title_norm:
        return 58.0
    if any(query_norm in a for a in artists_norm):
        return 52.0
    if compact_q and (
        t_py.startswith(compact_q)
        or t_init.startswith(compact_q)
        or any(p.startswith(compact_q) for p in a_pys)
        or any(i.startswith(compact_q) for i in a_inits)
    ):
        return 50.0
    if query_norm in album_norm or any(query_norm in s for s in styles_norm):
        return 44.0
    if compact_q and (
        compact_q in t_py
        or compact_q in t_init
        or any(compact_q in p for p in a_pys)
        or any(compact_q in i for i in a_inits)
    ):
        return 42.0
    if lyric_matched:
        return 40.0

    if tokens:
        combined_all = " ".join(
            [title_norm, *artists_norm, album_norm, *styles_norm, t_py, t_init, *a_pys, *a_inits]
        )
        matched = sum(1 for tok in tokens if tok in combined_all)
        if matched > 0:
            return round(34.0 * (matched / len(tokens)), 4)

    if trgm_sim > 0.0:
        return round(min(38.0, 20.0 + trgm_sim * 25.0), 4)
    return 0.0


def score_song_hit(
    *,
    text_score: float,
    sort: str,
    profile: UserProfile | None,
    song_styles: set[int],
    song_artists: set[int],
    hot_count: int,
    max_hot: int,
    has_audio: bool,
    release_time: date | None,
    song_id: int,
) -> tuple:
    """Return a descending sort key tuple for the requested sort mode."""
    if sort == "pure":
        return (round(text_score, 4), -song_id)

    if sort == "hot":
        return (hot_count, round(text_score, 4), -song_id)

    if sort == "latest":
        return (release_time or date.min, round(text_score, 4), -song_id)

    # Default "relevance": text match dominates; personal preference & hot gently tiebreak.
    personal_norm = 0.0
    if profile and profile.has_preferences:
        style_norm = 0.0
        if profile.style_weights and song_styles:
            max_style = max(profile.style_weights.values())
            if max_style > 0:
                best = max((profile.style_weights.get(s, 0.0) for s in song_styles), default=0.0)
                style_norm = best / max_style
        artist_norm = 0.0
        if profile.artist_weights and song_artists:
            max_artist = max(profile.artist_weights.values())
            if max_artist > 0:
                best = max((profile.artist_weights.get(a, 0.0) for a in song_artists), default=0.0)
                artist_norm = best / max_artist
        personal_norm = max(style_norm, artist_norm)

    hot_norm = math.log1p(hot_count) / math.log1p(max_hot) if max_hot > 0 else 0.0
    total = (
        text_score
        + W_PERSONAL_BOOST * personal_norm
        + W_HOT_BOOST * hot_norm
        + (W_AUDIO_BOOST if has_audio else 0.0)
    )
    return (round(total, 4), round(text_score, 4), -song_id)
