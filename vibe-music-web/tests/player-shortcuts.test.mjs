import assert from "node:assert/strict";
import test from "node:test";
import {
  handlePlayerShortcut,
  resolvePlayerShortcut,
} from "../src/lib/player-shortcuts.ts";
import { createPlayerStore } from "../src/lib/player-store.ts";

function song(id) {
  return {
    songId: id,
    songName: `Song ${id}`,
    artistName: "Artist",
    album: "Album",
    duration: "120.00",
    coverUrl: null,
    audioUrl: `/media/songs/${id}.mp3`,
    likeStatus: 0,
    releaseTime: null,
  };
}

test("resolvePlayerShortcut ignores empty queue, modifiers, editable fields, repeat, and Space on buttons", () => {
  assert.equal(resolvePlayerShortcut({ key: " ", code: "Space" }, false), null);
  assert.equal(resolvePlayerShortcut({ key: " ", code: "Space", ctrlKey: true }, true), null);
  assert.equal(resolvePlayerShortcut({ key: "ArrowRight", metaKey: true }, true), null);
  assert.equal(resolvePlayerShortcut({ key: "ArrowLeft", altKey: true }, true), null);
  assert.equal(resolvePlayerShortcut({ key: " ", code: "Space", repeat: true }, true), null);
  assert.equal(resolvePlayerShortcut({ key: "m", repeat: true }, true), null);
  assert.equal(
    resolvePlayerShortcut({ key: " ", code: "Space", target: { tagName: "INPUT" } }, true),
    null,
  );
  assert.equal(
    resolvePlayerShortcut({ key: "m", target: { tagName: "TEXTAREA" } }, true),
    null,
  );
  assert.equal(
    resolvePlayerShortcut({ key: "ArrowRight", target: { tagName: "SELECT" } }, true),
    null,
  );
  assert.equal(
    resolvePlayerShortcut({ key: " ", code: "Space", target: { isContentEditable: true } }, true),
    null,
  );
  assert.equal(
    resolvePlayerShortcut({ key: " ", code: "Space", target: { tagName: "BUTTON" } }, true),
    null,
  );
  assert.equal(
    resolvePlayerShortcut(
      { key: " ", code: "Space", target: { tagName: "DIV", getAttribute: (n) => (n === "role" ? "tab" : null) } },
      true,
    ),
    null,
  );
});

test("handlePlayerShortcut drives play/pause, seek, track switch, volume, and mute", () => {
  const store = createPlayerStore();
  store.getState().playQueue([song(1), song(2)], 1);
  store.setState({ duration: 120, currentTime: 20, volume: 50, wantsToPlay: false });

  let prevented = 0;
  const press = (event) =>
    handlePlayerShortcut(
      { ...event, preventDefault: () => { prevented++; } },
      store.getState(),
    );

  assert.equal(press({ key: " ", code: "Space" }), true);
  assert.equal(store.getState().wantsToPlay, true);

  assert.equal(press({ key: "ArrowRight" }), true);
  assert.equal(store.getState().currentTime, 25);

  assert.equal(press({ key: "ArrowLeft" }), true);
  assert.equal(store.getState().currentTime, 20);

  assert.equal(press({ key: "ArrowUp" }), true);
  assert.equal(store.getState().volume, 55);

  assert.equal(press({ key: "ArrowDown" }), true);
  assert.equal(store.getState().volume, 50);

  assert.equal(press({ key: "M" }), true);
  assert.equal(store.getState().volume, 0);
  assert.equal(press({ key: "m" }), true);
  assert.equal(store.getState().volume, 50);

  assert.equal(press({ key: "ArrowRight", shiftKey: true }), true);
  assert.equal(store.getState().currentIndex, 1);

  assert.equal(press({ key: "ArrowLeft", shiftKey: true }), true);
  assert.equal(store.getState().currentIndex, 0);

  assert.equal(prevented, 9);

  // Seek shortcut does not fire when duration is unresolved
  store.setState({ duration: 0 });
  assert.equal(press({ key: "ArrowRight" }), false);
});
