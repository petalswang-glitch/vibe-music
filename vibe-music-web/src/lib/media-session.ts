import { mediaUrl } from "./media-url.ts";
import type { PlayerState, PlayerStore } from "./player-store.ts";

export type MediaSessionActionName =
  | "play"
  | "pause"
  | "previoustrack"
  | "nexttrack"
  | "seekto"
  | "seekbackward"
  | "seekforward";

export type MediaSessionPort = {
  metadata: MediaMetadata | null;
  playbackState?: "none" | "paused" | "playing";
  setActionHandler: (
    action: MediaSessionActionName,
    handler: ((details: MediaSessionActionDetails) => void) | null,
  ) => void;
  setPositionState?: (state?: MediaPositionState) => void;
};

type MetadataFactory = (init: MediaMetadataInit) => MediaMetadata;

const DEFAULT_SEEK_OFFSET = 5;
const POSITION_UPDATE_MS = 1000;
const ACTIONS: MediaSessionActionName[] = [
  "play",
  "pause",
  "previoustrack",
  "nexttrack",
  "seekto",
  "seekbackward",
  "seekforward",
];

function defaultSession(): MediaSessionPort | null {
  if (typeof navigator === "undefined" || !("mediaSession" in navigator)) {
    return null;
  }
  return navigator.mediaSession as unknown as MediaSessionPort;
}

function defaultMetadataFactory(): MetadataFactory | null {
  if (typeof MediaMetadata === "undefined") return null;
  return (init) => new MediaMetadata(init);
}

function buildMetadataInit(state: PlayerState): MediaMetadataInit | null {
  const song = state.queue[state.currentIndex];
  if (!song) return null;
  const cover = mediaUrl(song.coverUrl);
  const artwork: MediaImage[] = cover ? [{ src: cover }] : [];
  return {
    title: song.songName,
    artist: song.artistName ?? "",
    album: song.album ?? "",
    artwork,
  };
}

function tryCall(fn: () => void) {
  try {
    fn();
  } catch {
    // Unsupported actions or strict browser validation must never break playback.
  }
}

export function attachMediaSession(
  store: PlayerStore,
  options?: {
    session?: MediaSessionPort | null;
    createMetadata?: MetadataFactory | null;
    now?: () => number;
  },
): () => void {
  const session = options?.session === undefined ? defaultSession() : options.session;
  if (!session) return () => {};

  const createMetadata =
    options?.createMetadata === undefined
      ? defaultMetadataFactory()
      : options.createMetadata;
  const now = options?.now ?? Date.now;

  let lastSongKey = "";
  let lastPositionAt = 0;

  function syncMetadata(state: PlayerState) {
    const song = state.queue[state.currentIndex];
    const songKey = song
      ? `${song.songId}|${song.songName}|${song.artistName ?? ""}|${song.album}|${song.coverUrl ?? ""}`
      : "";
    if (songKey === lastSongKey) return;
    lastSongKey = songKey;
    const init = buildMetadataInit(state);
    if (!init) {
      session!.metadata = null;
      return;
    }
    session!.metadata = createMetadata
      ? createMetadata(init)
      : (init as unknown as MediaMetadata);
  }

  function syncPlaybackState(state: PlayerState) {
    if (!("playbackState" in session!)) return;
    const song = state.queue[state.currentIndex];
    session!.playbackState = !song
      ? "none"
      : state.isPlaying
        ? "playing"
        : "paused";
  }

  function syncPosition(state: PlayerState, force = false) {
    if (!session!.setPositionState) return;
    const song = state.queue[state.currentIndex];
    if (!song || !Number.isFinite(state.duration) || state.duration <= 0) {
      tryCall(() => session!.setPositionState?.());
      return;
    }
    const timestamp = now();
    if (!force && timestamp - lastPositionAt < POSITION_UPDATE_MS) return;
    lastPositionAt = timestamp;
    const position = Math.max(
      0,
      Math.min(
        Number.isFinite(state.currentTime) ? state.currentTime : 0,
        state.duration,
      ),
    );
    tryCall(() =>
      session!.setPositionState?.({
        duration: state.duration,
        position,
        playbackRate: 1,
      }),
    );
  }

  function register(
    action: MediaSessionActionName,
    handler: (details: MediaSessionActionDetails) => void,
  ) {
    tryCall(() => session!.setActionHandler(action, handler));
  }

  register("play", () => {
    const state = store.getState();
    if (state.currentIndex >= 0 && !state.wantsToPlay) state.toggle();
  });
  register("pause", () => {
    const state = store.getState();
    if (state.currentIndex >= 0 && state.wantsToPlay) state.toggle();
  });
  register("previoustrack", () => {
    store.getState().advance(-1);
  });
  register("nexttrack", () => {
    store.getState().advance(1);
  });
  register("seekto", (details) => {
    if (typeof details.seekTime === "number" && Number.isFinite(details.seekTime)) {
      store.getState().seek(details.seekTime);
    }
  });
  register("seekbackward", (details) => {
    const state = store.getState();
    const offset =
      typeof details.seekOffset === "number" && details.seekOffset > 0
        ? details.seekOffset
        : DEFAULT_SEEK_OFFSET;
    state.seek(state.currentTime - offset);
  });
  register("seekforward", (details) => {
    const state = store.getState();
    const offset =
      typeof details.seekOffset === "number" && details.seekOffset > 0
        ? details.seekOffset
        : DEFAULT_SEEK_OFFSET;
    state.seek(state.currentTime + offset);
  });

  const initial = store.getState();
  syncMetadata(initial);
  syncPlaybackState(initial);
  syncPosition(initial, true);

  const unsubscribe = store.subscribe((state, previous) => {
    if (
      state.queue !== previous.queue ||
      state.currentIndex !== previous.currentIndex
    ) {
      syncMetadata(state);
    }
    if (
      state.isPlaying !== previous.isPlaying ||
      state.currentIndex !== previous.currentIndex
    ) {
      syncPlaybackState(state);
    }
    const forcePosition =
      state.currentIndex !== previous.currentIndex ||
      state.duration !== previous.duration ||
      state.seekRevision !== previous.seekRevision ||
      state.isPlaying !== previous.isPlaying;
    if (forcePosition || state.currentTime !== previous.currentTime) {
      syncPosition(state, forcePosition);
    }
  });

  return () => {
    unsubscribe();
    for (const action of ACTIONS) {
      tryCall(() => session.setActionHandler(action, null));
    }
    session.metadata = null;
    if ("playbackState" in session) session.playbackState = "none";
  };
}
