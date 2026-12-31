"""Chinese pinyin/initials normalization and LRC lyric snippet extraction."""

import re
import unicodedata

from pypinyin import Style, lazy_pinyin

_SPACE_RE = re.compile(r"\s+")
_LRC_META_RE = re.compile(r"^\[(ti|ar|al|by|offset|re|ve|length):.*\]$", re.IGNORECASE)
_LRC_TIME_RE = re.compile(r"\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]")
_WORD_RE = re.compile(r"[\u4e00-\u9fff]|[a-zA-Z0-9]+")


def _fold(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return _SPACE_RE.sub(" ", stripped).strip().lower()


def build_pinyin_fields(text: str | None) -> tuple[str | None, str | None]:
    """Generate compact full pinyin and initials strings for search indexing."""
    if not text or not text.strip():
        return None, None
    cleaned = text.strip()
    full_parts = lazy_pinyin(cleaned, style=Style.NORMAL, errors="default")
    full = _fold("".join(full_parts))[:500] or None

    init_chars: list[str] = []
    for token in _WORD_RE.findall(cleaned):
        if "\u4e00" <= token[0] <= "\u9fff":
            letters = lazy_pinyin(token, style=Style.FIRST_LETTER, errors="ignore")
            if letters and letters[0]:
                init_chars.append(letters[0][0].lower())
        else:
            init_chars.append(token[0].lower())
    initials = "".join(init_chars)[:120] or None
    return full, initials


def strip_lrc_lines(lyric: str | None) -> list[str]:
    """Strip LRC metadata headers and timestamps into clean lyric lines."""
    if not lyric:
        return []
    lines: list[str] = []
    for raw in lyric.splitlines():
        stripped = raw.strip()
        if not stripped or _LRC_META_RE.match(stripped):
            continue
        plain = _LRC_TIME_RE.sub("", stripped).strip()
        if plain:
            lines.append(plain)
    return lines


def extract_lyric_snippet(
    lyric: str | None,
    tokens: list[str],
    *,
    query_norm: str = "",
    max_len: int = 80,
) -> str | None:
    """Return the best matching clean lyric line snippet for the given query tokens."""
    if not lyric or not tokens:
        return None
    lines = strip_lrc_lines(lyric)
    if not lines:
        return None

    best_line: str | None = None
    best_score = 0
    best_pos = 0
    for line in lines:
        norm_line = _fold(line)
        if not norm_line:
            continue
        score = 0
        pos = len(norm_line)
        if query_norm and query_norm in norm_line:
            score += len(tokens) * 3 + 2
            pos = norm_line.find(query_norm)
        else:
            hits = 0
            for tok in tokens:
                idx = norm_line.find(tok)
                if idx >= 0:
                    hits += 1
                    pos = min(pos, idx)
            if hits == 0:
                continue
            score += hits * 2
        if score > best_score:
            best_score = score
            best_line = line
            best_pos = pos

    if best_line is None:
        return None
    if len(best_line) <= max_len:
        return best_line
    start = max(0, best_pos - max_len // 3)
    end = min(len(best_line), start + max_len)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(best_line) else ""
    return f"{prefix}{best_line[start:end].strip()}{suffix}"
