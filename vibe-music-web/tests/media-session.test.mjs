import assert from "node:assert/strict";
import test from "node:test";
import { attachMediaSession } from "../src/lib/media-session.ts";
import { createPlayerStore } from "../src/lib/player-store.ts";

function song(id, coverUrl = `/media/covers/${id}.png`) {
  return {
    songId: id,
    songName: `Song ${id}`,
    artistName: `Artist ${id}`,
    album: `Album ${id}`,
    duration: "200.00",
    coverUrl,
    audioUrl: `/media/songs/${id}.mp3`,
    likeStatus: 0,
    releaseTime: "2025-01-01",
  };
}

function createFakeSession() {
  const handlers = new Map();
  const positions = [];
  return {
    metadata: null,
    playbackState: "none",
    handlers,
    positions,
    setActionHandler(action, handler) {
      handlers.set(action, handler);
    },
    setPositionState(state) {
      positions.push(state);
    },
  };
}

test("attachMediaSession syncs metadata, playbackState, clamped position, and safe artwork", () => {
  const store = createPlayerStore();
  const session = createFakeSession();
  let clock = 1000;
  const dispose = attachMediaSession(store, {
    session,
    createMetadata: (init) => init,
    now: () => clock,
  });

  assert.equal(session.metadata, null);
  assert.equal(session.playbackState, "none");

  store.getState().playQueue([song(1, "javascript:alert(1)"), song(2)], 1);
  assert.equal(session.metadata.title, "Song 1");
  assert.equal(session.metadata.artist, "Artist 1");
  assert.equal(session.metadata.album, "Album 1");
  assert.deepEqual(session.metadata.artwork, []);
  assert.equal(session.playbackState, "paused");

  store.setState({ isPlaying: true, duration: 180, currentTime: 250 });
  assert.equal(session.playbackState, "playing");
  assert.deepEqual(session.positions.at(-1), {
    duration: 180,
    position: 180,
    playbackRate: 1,
  });

  // Throttled timeupdate within 1s does not spam setPositionState
  const count = session.positions.length;
  clock = 1500;
  store.setState({ currentTime: 50 });
  assert.equal(session.positions.length, count);
  clock = 2100;
  store.setState({ currentTime: 51 });
  assert.equal(session.positions.length, count + 1);

  // Switch to song 2 with valid relative artwork
  store.getState().advance(1);
  assert.equal(session.metadata.title, "Song 2");
  assert.deepEqual(session.metadata.artwork, [{ src: "/media/covers/2.png" }]);

  dispose();
  assert.equal(session.metadata, null);
  assert.equal(session.playbackState, "none");
  for (const handler of session.handlers.values()) {
    assert.equal(handler, null);
  }
});

test("media session action handlers control playback, seeking, and track navigation", () => {
  const store = createPlayerStore();
  const session = createFakeSession();
  const dispose = attachMediaSession(store, {
    session,
    createMetadata: (init) => init,
  });

  store.getState().playQueue([song(1), song(2)], 1);
  store.setState({ duration: 200, currentTime: 20, wantsToPlay: false });

  session.handlers.get("play")({});
  assert.equal(store.getState().wantsToPlay, true);

  session.handlers.get("pause")({});
  assert.equal(store.getState().wantsToPlay, false);

  session.handlers.get("seekforward")({});
  assert.equal(store.getState().currentTime, 25);

  session.handlers.get("seekbackward")({ seekOffset: 10 });
  assert.equal(store.getState().currentTime, 15);

  session.handlers.get("seekto")({ seekTime: 88 });
  assert.equal(store.getState().currentTime, 88);

  session.handlers.get("nexttrack")({});
  assert.equal(store.getState().currentIndex, 1);

  session.handlers.get("previoustrack")({});
  assert.equal(store.getState().currentIndex, 0);

  dispose();
});

test("attachMediaSession degrades cleanly when session is missing or throws", () => {
  const store = createPlayerStore();
  const noop = attachMediaSession(store, { session: null });
  noop();

  const broken = {
    metadata: null,
    setActionHandler() {
      throw new Error("unsupported");
    },
    setPositionState() {
      throw new Error("invalid");
    },
  };
  const dispose = attachMediaSession(store, { session: broken, createMetadata: (init) => init });
  store.getState().playQueue([song(1)], 1);
  dispose();
});
