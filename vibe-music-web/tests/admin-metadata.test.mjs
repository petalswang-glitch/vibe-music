import assert from "node:assert/strict";
import test from "node:test";
import {
  defaultSelectedFields,
  previewCoverUrl,
} from "../src/lib/admin-metadata.ts";

const candidate = {
  source: "itunes",
  title: "six thirty",
  artist: "Ariana Grande",
  album: "Positions",
  releaseDate: "2020-10-30",
  durationSeconds: 183,
  coverUrl: "https://is1-ssl.mzstatic.com/image/thumb/600x600bb.jpg",
  genre: "Pop",
  hasSyncedLyrics: true,
  lyric: "[00:01.00]Line",
  score: 95,
};

test("defaultSelectedFields checks only empty fields that have candidate data", () => {
  const current = {
    songName: "six thirty",
    album: "Positions",
    releaseTime: "",
    lyric: "",
    hasCover: false,
  };
  assert.deepEqual(
    defaultSelectedFields(current, candidate, candidate.lyric),
    {
      songName: false,
      album: false,
      releaseTime: true,
      lyric: true,
      cover: true,
    },
  );
});

test("defaultSelectedFields does not check unavailable candidate fields", () => {
  const emptyCurrent = {
    songName: "",
    album: "",
    releaseTime: "",
    lyric: "",
    hasCover: true,
  };
  assert.deepEqual(
    defaultSelectedFields(
      emptyCurrent,
      { ...candidate, album: null, releaseDate: null, coverUrl: null },
      null,
    ),
    {
      songName: true,
      album: false,
      releaseTime: false,
      lyric: false,
      cover: false,
    },
  );
});

test("previewCoverUrl allows only trusted HTTPS metadata hosts", () => {
  assert.equal(previewCoverUrl(candidate.coverUrl), candidate.coverUrl);
  assert.equal(previewCoverUrl("https://coverartarchive.org/release/x/front"), "https://coverartarchive.org/release/x/front");
  assert.equal(previewCoverUrl("http://is1-ssl.mzstatic.com/a.jpg"), null);
  assert.equal(previewCoverUrl("https://evil.example/a.jpg"), null);
  assert.equal(previewCoverUrl(null), null);
});
