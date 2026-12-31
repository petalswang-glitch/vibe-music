import { createStore } from "zustand/vanilla";
import type { Song } from "../types/song.ts";

export type PlayMode = "order" | "shuffle" | "loop" | "single";
export const playModes: PlayMode[] = ["order", "shuffle", "loop", "single"];
export const modeLabels: Record<PlayMode, string> = {
  order: "顺序播放",
  shuffle: "随机播放",
  loop: "列表循环",
  single: "单曲循环",
};

export function trackIndex(
  index: number,
  length: number,
  mode: PlayMode,
  direction: 1 | -1,
  random = Math.random,
): number {
  if (length < 1) return -1;
  if (mode === "single") return Math.max(0, Math.min(index, length - 1));
  if (mode === "shuffle")
    return Math.min(length - 1, Math.max(0, Math.floor(random() * length)));
  if (mode === "order") {
    const next = index + direction;
    return next >= 0 && next < length ? next : -1;
  }
  return (((index + direction) % length) + length) % length;
}

function shuffleIds(
  ids: number[],
  random: () => number,
  avoidFirstId?: number,
): number[] {
  const pool = [...ids];
  for (let i = pool.length - 1; i > 0; i--) {
    const j = Math.floor(random() * (i + 1));
    [pool[i], pool[j]] = [pool[j], pool[i]];
  }
  if (pool.length > 1 && avoidFirstId !== undefined && pool[0] === avoidFirstId) {
    [pool[0], pool[pool.length - 1]] = [pool[pool.length - 1], pool[0]];
  }
  return pool;
}

const MAX_SHUFFLE_HISTORY = 100;

export type PlayerState = {
  queue: Song[];
  currentIndex: number;
  mode: PlayMode;
  volume: number;
  previousVolume: number;
  currentTime: number;
  bufferedTime: number;
  duration: number;
  wantsToPlay: boolean;
  isPlaying: boolean;
  isLoading: boolean;
  error: string | null;
  loadRevision: number;
  seekRevision: number;
  seekTarget: number;
  pendingResumeTime: number | null;
  shuffleHistory: number[];
  shuffleRemaining: number[];
  playSong: (song: Song) => void;
  playQueue: (songs: Song[], selectedId?: number) => void;
  selectTrack: (songId: number) => void;
  removeTrack: (songId: number) => void;
  clear: () => void;
  toggle: () => void;
  advance: (direction: 1 | -1) => void;
  seek: (seconds: number) => void;
  setVolume: (volume: number) => void;
  toggleMute: () => void;
  cycleMode: () => void;
  resetLikes: () => void;
  setSongLike: (id: number, liked: boolean) => void;
};

function durationOf(song?: Song): number {
  const seconds = Number(song?.duration ?? 0);
  return Number.isFinite(seconds) && seconds > 0 ? seconds : 0;
}

function distinct(songs: Song[]): Song[] {
  const seen = new Set<number>();
  return songs.filter((song) => {
    if (seen.has(song.songId)) return false;
    seen.add(song.songId);
    return true;
  });
}

function resetShuffle(
  queue: Song[],
  currentIndex: number,
  random: () => number,
): { shuffleHistory: number[]; shuffleRemaining: number[] } {
  const currentId = queue[currentIndex]?.songId;
  if (currentId === undefined) return { shuffleHistory: [], shuffleRemaining: [] };
  const others = queue.map((song) => song.songId).filter((id) => id !== currentId);
  return {
    shuffleHistory: [currentId],
    shuffleRemaining: shuffleIds(others, random),
  };
}

export function createPlayerStore(options?: { random?: () => number }) {
  const random = options?.random ?? Math.random;
  return createStore<PlayerState>((set, get) => ({
    queue: [],
    currentIndex: -1,
    mode: "order",
    volume: 50,
    previousVolume: 50,
    currentTime: 0,
    bufferedTime: 0,
    duration: 0,
    wantsToPlay: false,
    isPlaying: false,
    isLoading: false,
    error: null,
    loadRevision: 0,
    seekRevision: 0,
    seekTarget: 0,
    pendingResumeTime: null,
    shuffleHistory: [],
    shuffleRemaining: [],
    playSong(song) {
      const state = get();
      const index = state.queue.findIndex(
        (item) => item.songId === song.songId,
      );
      const queue =
        index < 0
          ? [...state.queue, song]
          : state.queue.map((item) =>
              item.songId === song.songId ? song : item,
            );
      const currentIndex = index < 0 ? queue.length - 1 : index;
      const shuffle =
        state.mode === "shuffle"
          ? resetShuffle(queue, currentIndex, random)
          : { shuffleHistory: [], shuffleRemaining: [] };
      set({
        queue,
        currentIndex,
        currentTime: 0,
        duration: durationOf(song),
        wantsToPlay: true,
        isPlaying: false,
        isLoading: true,
        error: null,
        pendingResumeTime: null,
        loadRevision: state.loadRevision + 1,
        ...shuffle,
      });
    },
    playQueue(songs, selectedId) {
      const queue = distinct(songs);
      if (!queue.length) {
        get().clear();
        return;
      }
      const selected = queue.findIndex((song) => song.songId === selectedId);
      const index = selected < 0 ? 0 : selected;
      set((state) => {
        const shuffle =
          state.mode === "shuffle"
            ? resetShuffle(queue, index, random)
            : { shuffleHistory: [], shuffleRemaining: [] };
        return {
          queue,
          currentIndex: index,
          currentTime: 0,
          duration: durationOf(queue[index]),
          wantsToPlay: true,
          isPlaying: false,
          isLoading: true,
          error: null,
          pendingResumeTime: null,
          loadRevision: state.loadRevision + 1,
          ...shuffle,
        };
      });
    },
    selectTrack(songId) {
      const song = get().queue.find((item) => item.songId === songId);
      if (song) get().playSong(song);
    },
    removeTrack(songId) {
      const state = get();
      const current = state.queue[state.currentIndex];
      const queue = state.queue.filter((song) => song.songId !== songId);
      if (queue.length === state.queue.length) return;
      if (!queue.length) {
        get().clear();
        return;
      }
      const validIds = new Set(queue.map((song) => song.songId));
      const shuffleHistory = state.shuffleHistory.filter((id) => validIds.has(id));
      const shuffleRemaining = state.shuffleRemaining.filter((id) => validIds.has(id));
      if (current?.songId !== songId) {
        set({
          queue,
          currentIndex: queue.findIndex(
            (song) => song.songId === current?.songId,
          ),
          shuffleHistory,
          shuffleRemaining,
        });
        return;
      }
      const index = Math.min(state.currentIndex, queue.length - 1);
      const nextId = queue[index]?.songId;
      const nextHistory =
        state.mode === "shuffle" && nextId !== undefined
          ? [...shuffleHistory.filter((id) => id !== nextId), nextId].slice(-MAX_SHUFFLE_HISTORY)
          : shuffleHistory;
      const nextRemaining =
        state.mode === "shuffle" && nextId !== undefined
          ? shuffleRemaining.filter((id) => id !== nextId)
          : shuffleRemaining;
      set({
        queue,
        currentIndex: index,
        currentTime: 0,
        duration: durationOf(queue[index]),
        isPlaying: false,
        isLoading: state.wantsToPlay,
        error: null,
        pendingResumeTime: null,
        loadRevision: state.loadRevision + 1,
        shuffleHistory: nextHistory,
        shuffleRemaining: nextRemaining,
      });
    },
    clear() {
      set((state) => ({
        queue: [],
        currentIndex: -1,
        currentTime: 0,
        duration: 0,
        wantsToPlay: false,
        isPlaying: false,
        isLoading: false,
        error: null,
        pendingResumeTime: null,
        loadRevision: state.loadRevision + 1,
        shuffleHistory: [],
        shuffleRemaining: [],
      }));
    },
    toggle() {
      if (get().currentIndex < 0) return;
      set((state) => ({ wantsToPlay: !state.wantsToPlay, error: null }));
    },
    advance(direction) {
      const state = get();
      if (state.queue.length < 1) return;
      if (state.mode === "shuffle") {
        const currentId = state.queue[state.currentIndex]?.songId;
        const validIds = new Set(state.queue.map((song) => song.songId));
        if (direction === -1) {
          const history = state.shuffleHistory.filter((id) => validIds.has(id));
          if (history.length > 1 && history[history.length - 1] === currentId) {
            const left = history.pop()!;
            const prevId = history[history.length - 1];
            const index = state.queue.findIndex((song) => song.songId === prevId);
            if (index >= 0) {
              const remaining = [
                left,
                ...state.shuffleRemaining.filter((id) => validIds.has(id) && id !== left),
              ];
              set({
                currentIndex: index,
                currentTime: 0,
                duration: durationOf(state.queue[index]),
                wantsToPlay: true,
                isPlaying: false,
                isLoading: true,
                error: null,
                pendingResumeTime: null,
                loadRevision: state.loadRevision + 1,
                shuffleHistory: history,
                shuffleRemaining: remaining,
              });
              return;
            }
          }
          // No prior shuffle history: keep current track playing from start.
          set((prev) => ({
            currentTime: 0,
            pendingResumeTime: null,
            seekTarget: 0,
            seekRevision: prev.seekRevision + 1,
          }));
          return;
        }
        let remaining = state.shuffleRemaining.filter(
          (id) => validIds.has(id) && id !== currentId,
        );
        if (!remaining.length) {
          remaining = shuffleIds(
            state.queue.map((song) => song.songId),
            random,
            currentId,
          );
        }
        const nextId = remaining.shift()!;
        const index = state.queue.findIndex((song) => song.songId === nextId);
        const history = [
          ...state.shuffleHistory.filter((id) => validIds.has(id)),
          ...(currentId !== undefined &&
          state.shuffleHistory[state.shuffleHistory.length - 1] !== currentId
            ? [currentId]
            : []),
          nextId,
        ].slice(-MAX_SHUFFLE_HISTORY);
        set({
          currentIndex: index,
          currentTime: 0,
          duration: durationOf(state.queue[index]),
          wantsToPlay: true,
          isPlaying: false,
          isLoading: true,
          error: null,
          pendingResumeTime: null,
          loadRevision: state.loadRevision + 1,
          shuffleHistory: history,
          shuffleRemaining: remaining,
        });
        return;
      }
      const index = trackIndex(
        state.currentIndex,
        state.queue.length,
        state.mode,
        direction,
        random,
      );
      if (index < 0) {
        if (direction === 1) {
          set({ wantsToPlay: false, isPlaying: false, isLoading: false });
        }
        return;
      }
      set({
        currentIndex: index,
        currentTime: 0,
        duration: durationOf(state.queue[index]),
        wantsToPlay: true,
        isPlaying: false,
        isLoading: true,
        error: null,
        pendingResumeTime: null,
        loadRevision: state.loadRevision + 1,
      });
    },
    seek(seconds) {
      if (!Number.isFinite(seconds)) return;
      const target = Math.max(0, Math.min(seconds, get().duration));
      set((state) => ({
        seekTarget: target,
        currentTime: target,
        pendingResumeTime: null,
        seekRevision: state.seekRevision + 1,
      }));
    },
    setVolume(value) {
      if (!Number.isFinite(value)) return;
      const volume = Math.max(0, Math.min(100, value));
      set((state) => ({
        volume,
        previousVolume: volume > 0 ? volume : state.previousVolume,
      }));
    },
    toggleMute() {
      const state = get();
      state.setVolume(state.volume === 0 ? state.previousVolume : 0);
    },
    cycleMode() {
      set((state) => {
        const mode = playModes[(playModes.indexOf(state.mode) + 1) % playModes.length];
        const shuffle =
          mode === "shuffle"
            ? resetShuffle(state.queue, state.currentIndex, random)
            : { shuffleHistory: [], shuffleRemaining: [] };
        return { mode, ...shuffle };
      });
    },
    resetLikes() {
      set((state) => ({
        queue: state.queue.map((song) => ({ ...song, likeStatus: 0 })),
      }));
    },
    setSongLike(id, liked) {
      set((state) => ({
        queue: state.queue.map((song) =>
          song.songId === id ? { ...song, likeStatus: Number(liked) } : song,
        ),
      }));
    },
  }));
}

export type PlayerStore = ReturnType<typeof createPlayerStore>;

export function restorePlayer(store: PlayerStore, value: unknown) {
  if (
    !value ||
    typeof value !== "object" ||
    !("version" in value) ||
    value.version !== 1
  )
    return;
  const record = value as {
    queue?: unknown;
    currentIndex?: unknown;
    volume?: unknown;
    mode?: unknown;
    currentTime?: unknown;
  };
  if (!Array.isArray(record.queue)) return;
  const queue = distinct(
    record.queue.filter((item): item is Song => {
      if (!item || typeof item !== "object") return false;
      const row = item as Partial<Song>;
      return (
        Number.isSafeInteger(row.songId) &&
        Number(row.songId) > 0 &&
        typeof row.songName === "string" &&
        typeof row.album === "string" &&
        (row.audioUrl === null || typeof row.audioUrl === "string") &&
        (row.artistName === null || typeof row.artistName === "string") &&
        (row.coverUrl === null || typeof row.coverUrl === "string") &&
        (row.duration === null || typeof row.duration === "string") &&
        (row.releaseTime === null || typeof row.releaseTime === "string") &&
        (row.likeStatus === null ||
          row.likeStatus === 0 ||
          row.likeStatus === 1)
      );
    }),
  );
  const index =
    typeof record.currentIndex === "number" &&
    Number.isInteger(record.currentIndex)
      ? Math.max(0, Math.min(record.currentIndex, queue.length - 1))
      : 0;
  const currentIndex = queue.length ? index : -1;
  const duration = durationOf(queue[currentIndex]);
  const mode: PlayMode =
    typeof record.mode === "string" &&
    playModes.includes(record.mode as PlayMode)
      ? (record.mode as PlayMode)
      : "order";
  const rawTime =
    typeof record.currentTime === "number" && Number.isFinite(record.currentTime)
      ? Math.max(0, record.currentTime)
      : 0;
  const currentTime =
    currentIndex < 0 ? 0 : duration > 0 ? Math.min(rawTime, duration) : rawTime;
  const shuffle =
    mode === "shuffle"
      ? resetShuffle(queue, currentIndex, Math.random)
      : { shuffleHistory: [], shuffleRemaining: [] };
  store.setState({
    queue,
    currentIndex,
    mode,
    currentTime,
    duration,
    pendingResumeTime: currentTime > 0 ? currentTime : null,
    wantsToPlay: false,
    isPlaying: false,
    ...shuffle,
  });
  if (typeof record.volume === "number")
    store.getState().setVolume(record.volume);
}

export function playerSnapshot(state: PlayerState) {
  return {
    version: 1,
    queue: state.queue,
    currentIndex: state.currentIndex,
    mode: state.mode,
    volume: state.volume,
    currentTime:
      Number.isFinite(state.currentTime) && state.currentTime > 0
        ? state.currentTime
        : 0,
  };
}
