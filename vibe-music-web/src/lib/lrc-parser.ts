export type SyncedLyricLine = {
  time: number;
  text: string;
};

export type PlainLyricLine = {
  time: null;
  text: string;
};

export type ParsedLyrics =
  | { mode: "empty"; lines: [] }
  | { mode: "plain"; lines: PlainLyricLine[] }
  | { mode: "synced"; lines: SyncedLyricLine[] };

const TIMESTAMP_PATTERN = /\[(\d{1,3}):(\d{1,2})(?:[.:](\d{1,3}))?\]/g;
const OFFSET_PATTERN = /^\[offset:\s*([+-]?\d+)\s*\]$/i;
const META_PATTERN = /^\[(?:ti|ar|al|by|length|re|ve|id):.*\]$/i;

function toSeconds(minutes: string, seconds: string, fraction?: string): number {
  const min = Number(minutes);
  const sec = Number(seconds);
  if (!Number.isFinite(min) || !Number.isFinite(sec) || sec >= 60) return Number.NaN;
  if (!fraction) return min * 60 + sec;
  const normalized = fraction.length === 1
    ? Number(fraction) / 10
    : fraction.length === 2
      ? Number(fraction) / 100
      : Number(fraction) / 1000;
  return min * 60 + sec + normalized;
}

export function parseLyrics(raw: string | null | undefined): ParsedLyrics {
  if (!raw) return { mode: "empty", lines: [] };
  const rows = raw.replace(/^\uFEFF/, "").split(/\r?\n/);

  let offsetSeconds = 0;
  const synced: SyncedLyricLine[] = [];
  const plain: PlainLyricLine[] = [];

  for (const rawRow of rows) {
    const row = rawRow.trim();
    if (!row) continue;

    const offsetMatch = OFFSET_PATTERN.exec(row);
    if (offsetMatch) {
      offsetSeconds = Number(offsetMatch[1]) / 1000;
      continue;
    }
    if (META_PATTERN.test(row)) continue;

    const matches = [...row.matchAll(TIMESTAMP_PATTERN)];
    if (matches.length > 0) {
      const text = row.replace(TIMESTAMP_PATTERN, "").trim();
      for (const match of matches) {
        const time = toSeconds(match[1], match[2], match[3]);
        if (!Number.isFinite(time)) continue;
        if (text) {
          synced.push({ time: Math.max(0, time - offsetSeconds), text });
        }
      }
      continue;
    }

    plain.push({ time: null, text: row });
  }

  if (synced.length > 0) {
    // Stable sort keeps original order for lines sharing the exact same timestamp.
    const sorted = synced
      .map((line, index) => ({ line, index }))
      .sort((a, b) => a.line.time - b.line.time || a.index - b.index)
      .map((item) => item.line);
    return { mode: "synced", lines: sorted };
  }

  if (plain.length > 0) {
    return { mode: "plain", lines: plain };
  }
  return { mode: "empty", lines: [] };
}

/**
 * Binary search for the active lyric line index at `currentTime`.
 * Returns -1 when playback has not reached the first timed line yet.
 */
export function findActiveLyricIndex(
  lines: readonly { time: number }[],
  currentTime: number,
): number {
  if (lines.length === 0 || !Number.isFinite(currentTime)) return -1;
  let low = 0;
  let high = lines.length - 1;
  let answer = -1;
  while (low <= high) {
    const mid = (low + high) >> 1;
    if (lines[mid].time <= currentTime) {
      answer = mid;
      low = mid + 1;
    } else {
      high = mid - 1;
    }
  }
  return answer;
}
