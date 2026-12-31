import assert from "node:assert/strict";
import test from "node:test";
import {
  clearSearchHistory,
  pushSearchHistory,
  readSearchHistory,
  removeSearchHistoryItem,
  splitHighlightParts,
} from "../src/lib/search-helpers.ts";

function memoryStorage() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => {
      map.set(k, String(v));
    },
    removeItem: (k) => {
      map.delete(k);
    },
  };
}

test("search history deduplicates case-insensitively, caps at 10, and removes/clears", () => {
  const storage = memoryStorage();
  assert.deepEqual(readSearchHistory(storage), []);
  for (let i = 1; i <= 12; i++) {
    pushSearchHistory(`Track ${i}`, storage);
  }
  const history = readSearchHistory(storage);
  assert.equal(history.length, 10);
  assert.equal(history[0], "Track 12");
  assert.equal(history[9], "Track 3");

  // Re-searching moves item to front without duplicating
  const updated = pushSearchHistory("  track 5  ", storage);
  assert.equal(updated.length, 10);
  assert.equal(updated[0], "track 5");
  assert.equal(updated.filter((x) => x.toLowerCase() === "track 5").length, 1);

  const removed = removeSearchHistoryItem("TRACK 5", storage);
  assert.equal(removed.length, 9);
  assert.ok(!removed.some((x) => x.toLowerCase() === "track 5"));

  assert.deepEqual(clearSearchHistory(storage), []);
  assert.deepEqual(readSearchHistory(storage), []);
});

test("splitHighlightParts splits multi-token matches safely without regex injection", () => {
  const parts = splitHighlightParts("Ed Sheeran - Perfect (Live)", "perfect (live)");
  assert.deepEqual(parts, [
    { text: "Ed Sheeran - ", match: false },
    { text: "Perfect", match: true },
    { text: " ", match: false },
    { text: "(Live)", match: true },
  ]);
  assert.deepEqual(splitHighlightParts("Hello", ""), [{ text: "Hello", match: false }]);
});


import { shouldReportSkip } from "../src/lib/listening-recorder.ts";

test("shouldReportSkip only triggers for deliberate 2s-15s skips below half track duration", () => {
  assert.equal(shouldReportSkip(0.5, 200), false);
  assert.equal(shouldReportSkip(5, 200), true);
  assert.equal(shouldReportSkip(15, 200), true);
  assert.equal(shouldReportSkip(16, 200), false);
  // Short 12s interlude skipped at 8s (>50%) should not count as dislike
  assert.equal(shouldReportSkip(8, 12), false);
  assert.equal(shouldReportSkip(4, 0), true);
});
