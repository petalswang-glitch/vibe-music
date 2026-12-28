"use client";

import { useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { Search } from "lucide-react";
import { AdminDialog } from "@/components/admin-dialog";
import { AdminMetadataDialog } from "@/components/admin-metadata-dialog";
import { adminClient, adminPost, adminRevision } from "@/lib/admin-api";
import {
  songStyles,
  songPayload,
  type ManagedSong,
  type SongValues,
  type ArtistOption,
} from "@/lib/admin-songs";
import { authError } from "@/providers/auth-provider";

export function AdminSongForm({
  song,
  artist,
  onClose,
  onSaved,
  onCoverApplied,
}: {
  song: ManagedSong | null;
  artist: ArtistOption | null;
  onClose: () => void;
  onSaved: () => Promise<void>;
  onCoverApplied?: () => Promise<void>;
}) {
  const form = useRef<HTMLFormElement>(null);
  const lrcInput = useRef<HTMLInputElement>(null);
  const [lrcError, setLrcError] = useState<string | null>(null);
  const [metadataOpen, setMetadataOpen] = useState(false);
  const [coverApplied, setCoverApplied] = useState(false);
  const [values, setValues] = useState<SongValues>(() => ({
    songName: song?.songName ?? "",
    album: song?.album ?? "",
    releaseTime: song?.releaseTime ?? "",
    styles: song?.style?.split(",").filter(Boolean) ?? [],
    lyric: song?.lyric ?? "",
  }));
  const mutation = useMutation({
    mutationFn: async () => {
      const revision = adminRevision();
      const body = songPayload(values, artist?.artistId ?? null, song?.songId);
      if (song) {
        const { data } = await adminClient.put("/admin/updateSong", body);
        if (data.code !== 0) throw new Error(data.message);
      } else await adminPost("/admin/addSong", body);
      return revision;
    },
    onSuccess: async (revision) => {
      if (revision === adminRevision()) await onSaved();
    },
  });
  const field =
    "mt-2 w-full rounded-md border bg-background px-3 py-2 outline-none focus:border-primary disabled:opacity-50";
  function change(key: "songName" | "album" | "releaseTime", value: string) {
    setValues((current) => ({ ...current, [key]: value }));
    mutation.reset();
  }
  return (
    <AdminDialog
      title={song ? "修改歌曲" : "新增歌曲"}
      wide
      busy={mutation.isPending}
      error={
        mutation.isError ? authError(mutation.error, "保存失败，请重试") : null
      }
      onClose={onClose}
      onConfirm={() => {
        if (form.current?.reportValidity()) mutation.mutate();
      }}
    >
      <form
        ref={form}
        onSubmit={(event) => {
          event.preventDefault();
          if (!mutation.isPending) mutation.mutate();
        }}
        className="grid gap-5 sm:grid-cols-2"
      >
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border bg-muted/20 px-3 py-2 sm:col-span-2">
          <span className="text-xs text-muted-foreground">
            {coverApplied
              ? "封面已安全转存至 MinIO，请继续确认并保存文本/歌词字段。"
              : "可在线搜索公开的专辑、发行日期、高清封面与 LRC 同步歌词并按需回填。"}
          </span>
          <button
            type="button"
            disabled={mutation.isPending}
            onClick={() => setMetadataOpen(true)}
            className="inline-flex items-center gap-1.5 rounded border bg-background px-3 py-1.5 text-xs font-medium hover:bg-muted disabled:opacity-50"
          >
            <Search size={13} />
            在线搜索歌曲信息
          </button>
        </div>
        <label className="text-sm">
          歌手
          <input
            value={song?.artistName ?? artist?.artistName ?? ""}
            disabled
            className={field}
          />
        </label>
        {song ? (
          <label className="text-sm">
            歌曲编号
            <input value={song.songId} disabled className={field} />
          </label>
        ) : (
          <label className="text-sm">
            歌手编号
            <input value={artist?.artistId ?? ""} disabled className={field} />
          </label>
        )}
        <label className="text-sm">
          歌名
          <input
            required
            maxLength={255}
            value={values.songName}
            disabled={mutation.isPending}
            onChange={(e) => change("songName", e.target.value)}
            className={field}
          />
        </label>
        <label className="text-sm">
          专辑
          <input
            required
            maxLength={255}
            value={values.album}
            disabled={mutation.isPending}
            onChange={(e) => change("album", e.target.value)}
            className={field}
          />
        </label>
        <label className="text-sm">
          发行日期
          <input
            type="date"
            value={values.releaseTime}
            disabled={mutation.isPending}
            onChange={(e) => change("releaseTime", e.target.value)}
            className={field}
          />
          <span className="mt-1 block text-xs text-muted-foreground">留空表示未知</span>
        </label>
        <fieldset disabled={mutation.isPending} className="sm:col-span-2">
          <legend className="text-sm">曲风（可多选）</legend>
          <div className="mt-3 flex flex-wrap gap-2">
            {[
              ...new Set([
                ...songStyles,
                ...(song?.style?.split(",").filter(Boolean) ?? []),
              ]),
            ].map((style) => (
              <label
                key={style}
                className="flex items-center gap-2 rounded border px-2 py-1.5 text-sm"
              >
                <input
                  type="checkbox"
                  checked={values.styles.includes(style)}
                  onChange={(event) => {
                    setValues((current) => ({
                      ...current,
                      styles: event.target.checked
                        ? [...current.styles, style]
                        : current.styles.filter((item) => item !== style),
                    }));
                    mutation.reset();
                  }}
                />
                {style}
              </label>
            ))}
          </div>
        </fieldset>
        <div className="sm:col-span-2">
          <div className="flex items-center justify-between gap-3">
            <label htmlFor="admin-song-lyric" className="text-sm">
              歌词（支持 LRC 时间轴或纯文本）
            </label>
            <div className="flex items-center gap-2">
              <input
                ref={lrcInput}
                type="file"
                accept=".lrc,.txt,text/plain"
                className="sr-only"
                onChange={async (event) => {
                  const file = event.target.files?.[0];
                  event.target.value = "";
                  if (!file) return;
                  if (file.size > 200 * 1024) {
                    setLrcError("歌词文件不能超过 200KB");
                    return;
                  }
                  const text = await file.text();
                  if (text.length > 50000) {
                    setLrcError("歌词内容不能超过 50000 个字符");
                    return;
                  }
                  setLrcError(null);
                  setValues((current) => ({ ...current, lyric: text }));
                  mutation.reset();
                }}
              />
              <button
                type="button"
                disabled={mutation.isPending}
                onClick={() => lrcInput.current?.click()}
                className="rounded border px-2.5 py-1 text-xs hover:bg-muted disabled:opacity-50"
              >
                导入 .lrc 文件
              </button>
            </div>
          </div>
          <textarea
            id="admin-song-lyric"
            rows={6}
            maxLength={50000}
            value={values.lyric ?? ""}
            disabled={mutation.isPending}
            placeholder={"[00:00.00]示例第一句\n[00:04.50]示例第二句"}
            onChange={(event) => {
              setLrcError(null);
              setValues((current) => ({ ...current, lyric: event.target.value }));
              mutation.reset();
            }}
            className={`${field} font-mono text-xs leading-relaxed`}
          />
          {lrcError && (
            <p role="alert" className="mt-1 text-xs text-destructive">
              {lrcError}
            </p>
          )}
          <span className="mt-1 block text-xs text-muted-foreground">
            留空表示暂无歌词；前台详情页会自动解析时间轴并支持点击跳转
          </span>
        </div>
        <button type="submit" className="sr-only" tabIndex={-1}>
          保存歌曲
        </button>
      </form>
      {metadataOpen && (
        <AdminMetadataDialog
          songId={song?.songId}
          artistName={song?.artistName ?? artist?.artistName ?? ""}
          current={{
            songName: values.songName,
            album: values.album,
            releaseTime: values.releaseTime,
            lyric: values.lyric ?? "",
            hasCover: Boolean(song?.coverUrl) || coverApplied,
          }}
          onClose={() => setMetadataOpen(false)}
          onApply={(patch) => {
            setMetadataOpen(false);
            setValues((current) => ({
              ...current,
              ...(patch.songName !== undefined ? { songName: patch.songName } : {}),
              ...(patch.album !== undefined ? { album: patch.album } : {}),
              ...(patch.releaseTime !== undefined ? { releaseTime: patch.releaseTime } : {}),
              ...(patch.lyric !== undefined ? { lyric: patch.lyric } : {}),
            }));
            if (patch.coverApplied) {
              setCoverApplied(true);
              void onCoverApplied?.();
            }
            setLrcError(null);
            mutation.reset();
          }}
        />
      )}
    </AdminDialog>
  );
}
