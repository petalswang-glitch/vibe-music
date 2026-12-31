import type { Song } from "@/types/song";

export type SearchType = "all" | "song" | "artist" | "album" | "playlist";
export type SearchSort = "relevance" | "pure" | "hot" | "latest";

export type SearchArtistItem = {
  artistId: number;
  artistName: string;
  avatar: string | null;
  area: string | null;
};

export type SearchAlbumItem = {
  albumId: number;
  title: string;
  artistId: number | null;
  artistName: string | null;
  coverUrl: string | null;
  releaseDate: string | null;
};

export type SearchPlaylistItem = {
  playlistId: number;
  title: string;
  coverUrl: string | null;
  style: string | null;
};

export type SearchSongItem = Song & {
  matchedLyric?: string | null;
};

export type UnifiedSearchData = {
  query: string;
  type: SearchType;
  sort: SearchSort;
  songs: { total: number; items: SearchSongItem[] };
  artists: { total: number; items: SearchArtistItem[] };
  albums: { total: number; items: SearchAlbumItem[] };
  playlists: { total: number; items: SearchPlaylistItem[] };
};

export type SuggestItem = {
  kind: "song" | "artist" | "album" | "playlist";
  id: number;
  label: string;
  subtitle: string | null;
  coverUrl: string | null;
};

export type SuggestData = {
  query: string;
  items: SuggestItem[];
};

export type HotSearchItem = {
  keyword: string;
  source: "query" | "chart" | "artist";
};

export type HotSearchData = {
  items: HotSearchItem[];
};

export type HighlightPart = { text: string; match: boolean };

export const SEARCH_HISTORY_KEY = "vibe-music-search-history-v1";
const MAX_HISTORY_ITEMS = 10;

type StorageLike = Pick<Storage, "getItem" | "setItem" | "removeItem">;

function getDefaultStorage(): StorageLike | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage;
  } catch {
    return null;
  }
}

export function readSearchHistory(storage: StorageLike | null = getDefaultStorage()): string[] {
  if (!storage) return [];
  try {
    const raw = storage.getItem(SEARCH_HISTORY_KEY);
    if (!raw) return [];
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is string => typeof item === "string")
      .map((item) => item.trim())
      .filter((item) => item.length > 0 && item.length <= 60)
      .slice(0, MAX_HISTORY_ITEMS);
  } catch {
    return [];
  }
}

export function pushSearchHistory(
  keyword: string,
  storage: StorageLike | null = getDefaultStorage(),
): string[] {
  const cleaned = keyword.trim().replace(/\s+/g, " ");
  const existing = readSearchHistory(storage);
  if (!cleaned || cleaned.length > 60) return existing;
  const lower = cleaned.toLowerCase();
  const next = [cleaned, ...existing.filter((item) => item.toLowerCase() !== lower)].slice(
    0,
    MAX_HISTORY_ITEMS,
  );
  if (storage) {
    try {
      storage.setItem(SEARCH_HISTORY_KEY, JSON.stringify(next));
    } catch {
      // Ignore quota / privacy mode errors
    }
  }
  return next;
}

export function removeSearchHistoryItem(
  keyword: string,
  storage: StorageLike | null = getDefaultStorage(),
): string[] {
  const target = keyword.trim().toLowerCase();
  const next = readSearchHistory(storage).filter((item) => item.toLowerCase() !== target);
  if (storage) {
    try {
      storage.setItem(SEARCH_HISTORY_KEY, JSON.stringify(next));
    } catch {
      // Ignore storage errors
    }
  }
  return next;
}

export function clearSearchHistory(storage: StorageLike | null = getDefaultStorage()): string[] {
  if (storage) {
    try {
      storage.removeItem(SEARCH_HISTORY_KEY);
    } catch {
      // Ignore storage errors
    }
  }
  return [];
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

export function splitHighlightParts(text: string, query: string): HighlightPart[] {
  if (!text) return [];
  const tokens = Array.from(
    new Set(
      query
        .trim()
        .split(/\s+/)
        .filter((token) => token.length > 0),
    ),
  ).sort((a, b) => b.length - a.length);
  if (tokens.length === 0) return [{ text, match: false }];
  const pattern = new RegExp(`(${tokens.map(escapeRegExp).join("|")})`, "gi");
  const parts = text.split(pattern).filter((segment) => segment.length > 0);
  const lowerTokens = new Set(tokens.map((t) => t.toLowerCase()));
  return parts.map((segment) => ({
    text: segment,
    match: lowerTokens.has(segment.toLowerCase()),
  }));
}
