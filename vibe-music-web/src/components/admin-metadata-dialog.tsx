"use client";

import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { LoaderCircle, Search } from "lucide-react";
import { AdminDialog } from "@/components/admin-dialog";
import { adminClient, adminGet } from "@/lib/admin-api";
import {
  defaultSelectedFields,
  previewCoverUrl,
  type CurrentMetadata,
  type MetadataCandidate,
  type MetadataFieldKey,
  type MetadataSearchResult,
} from "@/lib/admin-metadata";
import { formatDuration } from "@/lib/format-duration";
import { authError } from "@/providers/auth-provider";

export type AppliedMetadataPatch = {
  songName?: string;
  album?: string;
  releaseTime?: string;
  lyric?: string;
  coverApplied?: boolean;
};

export function AdminMetadataDialog({
  songId,
  artistName,
  current,
  onClose,
  onApply,
}: {
  songId?: number;
  artistName: string;
  current: CurrentMetadata;
  onClose: () => void;
  onApply: (patch: AppliedMetadataPatch) => void;
}) {
  const [title, setTitle] = useState(current.songName);
  const [artist, setArtist] = useState(artistName);
  const [result, setResult] = useState<MetadataSearchResult | null>(null);
  const [selectedIdx, setSelectedIdx] = useState<number>(0);
  const [lyricIdx, setLyricIdx] = useState<number>(-1);
  const [fields, setFields] = useState<Record<MetadataFieldKey, boolean>>({
    songName: false,
    album: false,
    releaseTime: false,
    lyric: false,
    cover: false,
  });
  const [applyError, setApplyError] = useState<string | null>(null);
  const [applying, setApplying] = useState(false);

  const selected: MetadataCandidate | null =
    result?.items[selectedIdx] ?? null;
  const activeLyric =
    lyricIdx >= 0 && result?.lyrics[lyricIdx]
      ? result.lyrics[lyricIdx].lyric
      : selected?.lyric ?? (result?.lyrics[0]?.lyric ?? null);
  const activeLyricSynced =
    lyricIdx >= 0 && result?.lyrics[lyricIdx]
      ? result.lyrics[lyricIdx].hasSyncedLyrics
      : selected
        ? selected.hasSyncedLyrics
        : Boolean(result?.lyrics[0]?.hasSyncedLyrics);

  const searchMutation = useMutation({
    mutationFn: async () => {
      const params = new URLSearchParams({ title: title.trim() });
      if (artist.trim()) params.set("artist", artist.trim());
      return adminGet<MetadataSearchResult>(
        `/admin/metadata/search?${params.toString()}`,
      );
    },
    onSuccess: (data) => {
      setResult(data);
      setSelectedIdx(0);
      setLyricIdx(-1);
      setApplyError(null);
      const first = data.items[0];
      const lyric = first?.lyric ?? data.lyrics[0]?.lyric ?? null;
      if (first) {
        setFields(defaultSelectedFields(current, first, lyric));
      } else {
        setFields({
          songName: false,
          album: false,
          releaseTime: false,
          lyric: !current.lyric.trim() && Boolean(lyric),
          cover: false,
        });
      }
    },
  });

  function chooseCandidate(index: number) {
    setSelectedIdx(index);
    setLyricIdx(-1);
    const item = result?.items[index];
    if (item) {
      setFields(
        defaultSelectedFields(
          current,
          item,
          item.lyric ?? result?.lyrics[0]?.lyric ?? null,
        ),
      );
    }
  }

  async function confirmApply() {
    setApplyError(null);
    const patch: AppliedMetadataPatch = {};
    if (fields.songName && selected?.title) patch.songName = selected.title;
    if (fields.album && selected?.album) patch.album = selected.album;
    if (fields.releaseTime && selected?.releaseDate) {
      patch.releaseTime = selected.releaseDate;
    }
    if (fields.lyric && activeLyric) patch.lyric = activeLyric;

    if (fields.cover && selected?.coverUrl) {
      if (!songId) {
        setApplyError("请先保存新歌曲后再应用远程封面（转存到 MinIO）");
        return;
      }
      setApplying(true);
      try {
        const { data } = await adminClient.post(
          `/admin/songs/${songId}/applyCoverUrl`,
          { coverUrl: selected.coverUrl },
        );
        if (data.code !== 0) throw new Error(data.message || "封面转存失败");
        patch.coverApplied = true;
      } catch (error) {
        setApplyError(authError(error, "封面转存失败，请重试"));
        setApplying(false);
        return;
      }
      setApplying(false);
    }
    onApply(patch);
  }

  return (
    <AdminDialog
      title="在线搜索歌曲信息"
      wide
      busy={searchMutation.isPending || applying}
      error={
        applyError ??
        (searchMutation.isError
          ? authError(searchMutation.error, "搜索失败，请稍后重试")
          : null)
      }
      onClose={onClose}
      onConfirm={() => void confirmApply()}
    >
      <div className="space-y-4 text-sm">
        <div className="flex flex-wrap items-end gap-3">
          <label className="min-w-44 flex-1">
            歌名
            <input
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              className="mt-1.5 w-full rounded-md border bg-background px-3 py-2 outline-none focus:border-primary"
            />
          </label>
          <label className="min-w-40 flex-1">
            歌手
            <input
              value={artist}
              onChange={(event) => setArtist(event.target.value)}
              className="mt-1.5 w-full rounded-md border bg-background px-3 py-2 outline-none focus:border-primary"
            />
          </label>
          <button
            type="button"
            disabled={!title.trim() || searchMutation.isPending}
            onClick={() => searchMutation.mutate()}
            className="inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 text-white disabled:opacity-40"
          >
            {searchMutation.isPending ? (
              <LoaderCircle size={15} className="animate-spin" />
            ) : (
              <Search size={15} />
            )}
            搜索
          </button>
        </div>

        {result?.warnings.map((warning) => (
          <p key={warning} className="rounded border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs">
            {warning}
          </p>
        ))}

        {result &&
          result.warnings.length === 0 &&
          result.items.length === 0 &&
          result.lyrics.length === 0 && (
          <p className="py-6 text-center text-muted-foreground">未找到匹配的歌曲信息，请尝试调整关键词</p>
        )}

        {result && result.items.length > 0 && (
          <div className="max-h-56 space-y-2 overflow-y-auto pr-1">
            {result.items.map((item, index) => {
              const img = previewCoverUrl(item.coverUrl);
              const active = index === selectedIdx;
              return (
                <button
                  key={`${item.source}-${index}-${item.title}`}
                  type="button"
                  onClick={() => chooseCandidate(index)}
                  className={`flex w-full items-center gap-3 rounded-lg border p-2.5 text-left transition ${
                    active ? "border-primary bg-primary/5" : "hover:bg-muted/60"
                  }`}
                >
                  {img ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img src={img} alt="" className="h-12 w-12 shrink-0 rounded object-cover" />
                  ) : (
                    <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded bg-muted text-xs text-muted-foreground">
                      无图
                    </div>
                  )}
                  <div className="min-w-0 flex-1">
                    <p className="truncate font-medium">
                      {item.title}
                      {item.artist ? ` · ${item.artist}` : ""}
                    </p>
                    <p className="mt-0.5 truncate text-xs text-muted-foreground">
                      {item.album ?? "未知专辑"} · {item.releaseDate ?? "日期未知"}
                      {item.durationSeconds
                        ? ` · ${formatDuration(String(item.durationSeconds))}`
                        : ""}
                    </p>
                  </div>
                  <div className="shrink-0 text-right text-xs">
                    {item.hasSyncedLyrics ? (
                      <span className="rounded bg-primary/15 px-2 py-0.5 text-primary">含LRC歌词</span>
                    ) : item.lyric ? (
                      <span className="rounded bg-muted px-2 py-0.5 text-muted-foreground">纯文本歌词</span>
                    ) : (
                      <span className="text-muted-foreground">无匹配歌词</span>
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        )}

        {result && (selected || activeLyric) && (
          <div className="space-y-3 rounded-lg border bg-muted/20 p-3">
            <p className="text-xs font-medium text-muted-foreground">
              勾选要回填的字段（默认仅勾选当前为空的字段，避免覆盖已有信息）
            </p>
            <div className="grid gap-2 sm:grid-cols-2">
              {selected && (
                <>
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      checked={fields.songName}
                      onChange={(e) => setFields({ ...fields, songName: e.target.checked })}
                    />
                    <span className="min-w-0">
                      <span className="font-medium">歌名：</span>
                      <span className="break-all text-muted-foreground">{selected.title}</span>
                    </span>
                  </label>
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      checked={fields.album}
                      disabled={!selected.album}
                      onChange={(e) => setFields({ ...fields, album: e.target.checked })}
                    />
                    <span className="min-w-0">
                      <span className="font-medium">专辑：</span>
                      <span className="break-all text-muted-foreground">{selected.album ?? "无"}</span>
                    </span>
                  </label>
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      checked={fields.releaseTime}
                      disabled={!selected.releaseDate}
                      onChange={(e) => setFields({ ...fields, releaseTime: e.target.checked })}
                    />
                    <span>
                      <span className="font-medium">发行日期：</span>
                      <span className="text-muted-foreground">{selected.releaseDate ?? "无"}</span>
                    </span>
                  </label>
                  <label className="flex items-start gap-2">
                    <input
                      type="checkbox"
                      checked={fields.cover}
                      disabled={!selected.coverUrl}
                      onChange={(e) => setFields({ ...fields, cover: e.target.checked })}
                    />
                    <span>
                      <span className="font-medium">封面：</span>
                      <span className="text-muted-foreground">
                        {selected.coverUrl
                          ? songId
                            ? "安全转存到 MinIO"
                            : "需先保存新歌后再应用封面"
                          : "无"}
                      </span>
                    </span>
                  </label>
                </>
              )}
              <label className="flex items-start gap-2 sm:col-span-2">
                <input
                  type="checkbox"
                  checked={fields.lyric}
                  disabled={!activeLyric}
                  onChange={(e) => setFields({ ...fields, lyric: e.target.checked })}
                />
                <span className="min-w-0 flex-1">
                  <span className="font-medium">歌词：</span>
                  <span className="text-muted-foreground">
                    {activeLyric
                      ? activeLyricSynced
                        ? "LRC 同步歌词"
                        : "纯文本歌词"
                      : "无"}
                  </span>
                </span>
              </label>
            </div>
            {result.lyrics.length > 0 && (
              <label className="block text-xs">
                切换歌词版本
                <select
                  value={lyricIdx}
                  onChange={(e) => {
                    const next = Number(e.target.value);
                    setLyricIdx(next);
                    if (next >= 0) setFields((prev) => ({ ...prev, lyric: true }));
                  }}
                  className="mt-1 w-full rounded border bg-background px-2 py-1.5 text-xs"
                >
                  <option value={-1}>使用自动匹配歌词</option>
                  {result.lyrics.map((row, idx) => (
                    <option key={`${row.source}-${idx}`} value={idx}>
                      [{row.hasSyncedLyrics ? "LRC" : "纯文本"}] {row.title}
                      {row.artist ? ` - ${row.artist}` : ""}
                      {row.album ? ` (${row.album})` : ""}
                    </option>
                  ))}
                </select>
              </label>
            )}
            {activeLyric && (
              <pre className="max-h-28 overflow-y-auto whitespace-pre-wrap rounded border bg-background p-2 font-mono text-xs text-muted-foreground">
                {activeLyric.slice(0, 600)}
                {activeLyric.length > 600 ? "\n..." : ""}
              </pre>
            )}
          </div>
        )}
      </div>
    </AdminDialog>
  );
}
