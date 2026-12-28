export type MetadataCandidate = {
  source: string;
  title: string;
  artist: string | null;
  album: string | null;
  releaseDate: string | null;
  durationSeconds: number | null;
  coverUrl: string | null;
  genre: string | null;
  hasSyncedLyrics: boolean;
  lyric: string | null;
  score: number;
};

export type LyricCandidate = {
  source: string;
  title: string;
  artist: string | null;
  album: string | null;
  durationSeconds: number | null;
  hasSyncedLyrics: boolean;
  lyric: string;
};

export type MetadataSearchResult = {
  items: MetadataCandidate[];
  lyrics: LyricCandidate[];
  warnings: string[];
  cached: boolean;
};

export type MetadataFieldKey = "songName" | "album" | "releaseTime" | "lyric" | "cover";

export type CurrentMetadata = {
  songName: string;
  album: string;
  releaseTime: string;
  lyric: string;
  hasCover: boolean;
};

/**
 * Default-check only fields that are currently empty and provided by the candidate,
 * so administrators do not accidentally overwrite curated values.
 */
export function defaultSelectedFields(
  current: CurrentMetadata,
  candidate: MetadataCandidate,
  selectedLyric: string | null,
): Record<MetadataFieldKey, boolean> {
  return {
    songName: !current.songName.trim() && Boolean(candidate.title),
    album: !current.album.trim() && Boolean(candidate.album),
    releaseTime: !current.releaseTime.trim() && Boolean(candidate.releaseDate),
    lyric: !current.lyric.trim() && Boolean(selectedLyric),
    cover: !current.hasCover && Boolean(candidate.coverUrl),
  };
}

export function previewCoverUrl(url: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== "https:") return null;
    const host = parsed.hostname.toLowerCase();
    if (host.endsWith(".mzstatic.com") || host === "coverartarchive.org") {
      return url;
    }
    return null;
  } catch {
    return null;
  }
}
