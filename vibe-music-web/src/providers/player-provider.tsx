"use client";

import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { useStore } from "zustand";
import { createAudioController } from "@/lib/audio-controller";
import { createListeningRecorder, shouldReportSkip } from "@/lib/listening-recorder";
import { handlePlayerShortcut } from "@/lib/player-shortcuts";
import { getBrowserToken } from "@/lib/api-client";
import { createPlayerStore, playerSnapshot, restorePlayer, type PlayerState, type PlayerStore } from "@/lib/player-store";

const PlayerContext = createContext<PlayerStore | null>(null);
const storageKey = "vibe-music-player-v1";

export function PlayerProvider({ children }: { children: ReactNode }) {
  const [store] = useState(createPlayerStore);
  useEffect(() => {
    try {
      const value = localStorage.getItem(storageKey);
      if (value) restorePlayer(store, JSON.parse(value));
    } catch {
      // Private browsing, full storage or corrupt data must not disable playback.
    }
    const audio = new Audio();
    audio.preload = "metadata";
    const dispose = createAudioController(store, audio);
    const stopRecording = createListeningRecorder(audio, () => {
      const state = store.getState();
      const song = state.queue[state.currentIndex];
      const token = getBrowserToken();
      return song && token ? { songId: song.songId, token, revision: state.loadRevision } : null;
    }, async (songId, token) => {
      const response = await fetch(`/api/song/${songId}/listen`, {
        method: "POST",
        credentials: "include",
        headers: { Authorization: `Bearer ${token}` },
      });
      if (response.status === 401 && getBrowserToken() === token) {
        window.dispatchEvent(new Event("vibe-auth-expired"));
      }
      if (!response.ok) throw new Error("听歌记录暂时无法保存");
      const result = await response.json();
      if (result.code !== 0) throw new Error("听歌记录暂时无法保存");
    });
    let lastPersistedAt = 0;
    const persistIntervalMs = 5_000;
    const persistNow = (state = store.getState()) => {
      lastPersistedAt = Date.now();
      try { localStorage.setItem(storageKey, JSON.stringify(playerSnapshot(state))); } catch { /* Optional persistence. */ }
    };
    const unsubscribe = store.subscribe((state, previous) => {
      if (state.loadRevision !== previous.loadRevision) {
        const prevSong = previous.queue[previous.currentIndex];
        const nextSong = state.queue[state.currentIndex];
        const token = getBrowserToken();
        if (
          token &&
          prevSong &&
          prevSong.songId !== nextSong?.songId &&
          previous.wantsToPlay &&
          shouldReportSkip(previous.currentTime, previous.duration)
        ) {
          void fetch(`/api/song/${prevSong.songId}/skip`, {
            method: "POST",
            credentials: "include",
            headers: {
              Authorization: `Bearer ${token}`,
              "Content-Type": "application/json",
            },
            body: JSON.stringify({ playedMs: Math.round(previous.currentTime * 1000) }),
          }).catch(() => {});
        }
      }
      const immediate =
        state.queue !== previous.queue ||
        state.currentIndex !== previous.currentIndex ||
        state.volume !== previous.volume ||
        state.mode !== previous.mode ||
        state.wantsToPlay !== previous.wantsToPlay ||
        state.seekRevision !== previous.seekRevision;
      if (immediate) {
        persistNow(state);
        return;
      }
      if (state.currentTime !== previous.currentTime && Date.now() - lastPersistedAt >= persistIntervalMs) {
        persistNow(state);
      }
    });
    const flushOnHide = () => persistNow();
    const onKeyDown = (event: KeyboardEvent) => {
      handlePlayerShortcut(
        {
          code: event.code,
          key: event.key,
          shiftKey: event.shiftKey,
          ctrlKey: event.ctrlKey,
          metaKey: event.metaKey,
          altKey: event.altKey,
          repeat: event.repeat,
          defaultPrevented: event.defaultPrevented,
          target: event.target instanceof Element ? (event.target as HTMLElement) : null,
          preventDefault: () => event.preventDefault(),
        },
        store.getState(),
      );
    };
    window.addEventListener("pagehide", flushOnHide);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      window.removeEventListener("keydown", onKeyDown);
      window.removeEventListener("pagehide", flushOnHide);
      persistNow();
      unsubscribe();
      stopRecording();
      dispose();
    };
  }, [store]);
  return <PlayerContext.Provider value={store}>{children}</PlayerContext.Provider>;
}

export function usePlayer<T>(selector: (state: PlayerState) => T): T {
  const store = useContext(PlayerContext);
  if (!store) throw new Error("usePlayer requires PlayerProvider");
  return useStore(store, selector);
}
