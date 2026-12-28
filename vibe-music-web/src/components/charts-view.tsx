"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Flame, LoaderCircle, Play } from "lucide-react";
import { CoverImage } from "@/components/cover-image";
import { getApi } from "@/lib/api-client";
import { formatDuration } from "@/lib/format-duration";
import { useAuth } from "@/providers/auth-provider";
import { usePlayer } from "@/providers/player-provider";
import { viewerKey } from "@/lib/favorite-cache";
import type { Song } from "@/types/song";

type ChartItem = Song & { playCount: number; rank: number };
type ChartResponse = { window: "7d" | "30d"; items: ChartItem[] };

export function ChartsView() {
  const [windowKey, setWindowKey] = useState<"7d" | "30d">("7d");
  const { user, ready } = useAuth();
  const playQueue = usePlayer((state) => state.playQueue);

  const result = useQuery({
    queryKey: ["charts", windowKey, viewerKey(user?.userId)],
    enabled: ready,
    queryFn: ({ signal }) =>
      getApi<ChartResponse>(`/v1/songs/charts?window=${windowKey}&limit=20`, signal),
  });

  const items = result.data?.items ?? [];

  return (
    <section className="mx-auto max-w-5xl space-y-6">
      <header className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="flex items-center gap-2 font-serif-display text-3xl font-semibold">
            <Flame className="text-primary" size={28} aria-hidden="true" />
            热歌榜
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            基于真实有效播放事件实时统计（30 分钟内单曲去重）
          </p>
        </div>
        <div className="flex items-center gap-3">
          <div role="tablist" aria-label="榜单时间窗口" className="inline-flex rounded-lg border bg-muted/40 p-1">
            {(["7d", "30d"] as const).map((key) => (
              <button
                key={key}
                role="tab"
                type="button"
                aria-selected={windowKey === key}
                onClick={() => setWindowKey(key)}
                className={`rounded-md px-3.5 py-1.5 text-sm font-medium transition ${
                  windowKey === key
                    ? "bg-background text-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {key === "7d" ? "近 7 天" : "近 30 天"}
              </button>
            ))}
          </div>
          <button
            type="button"
            disabled={!items.length}
            onClick={() => playQueue(items)}
            className="inline-flex items-center gap-2 rounded-full bg-primary px-5 py-2 text-sm text-white disabled:opacity-40"
          >
            <Play size={16} />
            播放全部
          </button>
        </div>
      </header>

      {result.isPending ? (
        <div role="status" className="flex min-h-48 items-center justify-center gap-2 text-muted-foreground">
          <LoaderCircle size={18} className="animate-spin" />
          正在加载榜单...
        </div>
      ) : result.isError ? (
        <div role="alert" className="rounded-xl border p-10 text-center">
          <p className="text-sm text-muted-foreground">榜单加载失败，请稍后重试</p>
        </div>
      ) : !items.length ? (
        <div className="rounded-xl border border-dashed px-6 py-16 text-center text-muted-foreground">
          <p className="text-sm font-medium">当前时间窗口内暂无有效播放记录</p>
          <p className="mt-1 text-xs">去曲库听几首歌后，真实热度排行会自动出现在这里</p>
        </div>
      ) : (
        <div className="overflow-hidden rounded-xl border bg-card shadow-paper">
          <ul className="divide-y">
            {items.map((song) => (
              <li key={song.songId}>
                <button
                  type="button"
                  onClick={() => playQueue(items, song.songId)}
                  className="flex w-full items-center gap-4 px-5 py-3.5 text-left transition hover:bg-muted/60"
                >
                  <span
                    className={`w-7 shrink-0 text-center text-base font-semibold tabular-nums ${
                      song.rank <= 3 ? "text-primary" : "text-muted-foreground"
                    }`}
                  >
                    {song.rank}
                  </span>
                  <div className="w-12 shrink-0">
                    <CoverImage src={song.coverUrl} alt="" />
                  </div>
                  <div className="min-w-0 flex-1">
                    <p className="truncate text-sm font-medium">{song.songName}</p>
                    <p className="mt-0.5 truncate text-xs text-muted-foreground">
                      {song.artistName ?? "未知歌手"} · {song.album}
                    </p>
                  </div>
                  <span className="shrink-0 rounded-full bg-primary/10 px-2.5 py-0.5 text-xs tabular-nums text-primary">
                    {song.playCount} 次播放
                  </span>
                  <span className="hidden w-12 shrink-0 text-right text-xs tabular-nums text-muted-foreground sm:block">
                    {formatDuration(song.duration)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}
