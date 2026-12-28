import assert from "node:assert/strict";
import test from "node:test";
import { findActiveLyricIndex, parseLyrics } from "../src/lib/lrc-parser.ts";

test("parseLyrics returns empty for null, blank, or metadata-only input", () => {
  assert.deepEqual(parseLyrics(null), { mode: "empty", lines: [] });
  assert.deepEqual(parseLyrics("   \n\r\n  "), { mode: "empty", lines: [] });
  assert.deepEqual(parseLyrics("[ti:Title]\n[ar:Artist]\n[al:Album]"), {
    mode: "empty",
    lines: [],
  });
});

test("parseLyrics handles plain text lyrics without timestamps", () => {
  const result = parseLyrics("第一行\n\n第二行\n第三行");
  assert.equal(result.mode, "plain");
  assert.deepEqual(
    result.lines.map((line) => line.text),
    ["第一行", "第二行", "第三行"],
  );
  assert.ok(result.lines.every((line) => line.time === null));
});

test("parseLyrics parses synced LRC with multi-tag lines, sorting, BOM, and offset", () => {
  const lrc = [
    "\uFEFF[ti:Demo]",
    "[ar:Tester]",
    "[offset:500]",
    "[00:20.00][00:05.25]重复副歌",
    "[00:10.500]中间一句",
    "[00:10.500]同秒后一句",
    "[00:12.00]   ",
    "[00:01.0]开场",
  ].join("\r\n");

  const result = parseLyrics(lrc);
  assert.equal(result.mode, "synced");
  assert.deepEqual(result.lines, [
    { time: 0.5, text: "开场" },
    { time: 4.75, text: "重复副歌" },
    { time: 10, text: "中间一句" },
    { time: 10, text: "同秒后一句" },
    { time: 19.5, text: "重复副歌" },
  ]);
});

test("parseLyrics skips invalid seconds values and handles negative offset safely", () => {
  const lrc = "[offset:-1000]\n[00:65.00]非法秒\n[00:02.00]有效行";
  const result = parseLyrics(lrc);
  assert.equal(result.mode, "synced");
  assert.deepEqual(result.lines, [{ time: 3, text: "有效行" }]);
});

test("findActiveLyricIndex performs accurate binary search across boundaries", () => {
  const lines = [{ time: 5 }, { time: 10 }, { time: 10 }, { time: 20 }];
  assert.equal(findActiveLyricIndex([], 10), -1);
  assert.equal(findActiveLyricIndex(lines, Number.NaN), -1);
  assert.equal(findActiveLyricIndex(lines, 0), -1);
  assert.equal(findActiveLyricIndex(lines, 4.99), -1);
  assert.equal(findActiveLyricIndex(lines, 5), 0);
  assert.equal(findActiveLyricIndex(lines, 9.9), 0);
  assert.equal(findActiveLyricIndex(lines, 10), 2);
  assert.equal(findActiveLyricIndex(lines, 15), 2);
  assert.equal(findActiveLyricIndex(lines, 999), 3);
});
