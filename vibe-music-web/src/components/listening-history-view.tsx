"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { History, LoaderCircle, Play, Trash2 } from "lucide-react";
import { useState } from "react";
import { AuthDialog } from "@/components/auth-dialog";
import { Pagination } from "@/components/pagination";
import { SongTable } from "@/components/song-table";
import { apiClient, getApi } from "@/lib/api-client";
import { useAuth } from "@/providers/auth-provider";
import { usePlayer } from "@/providers/player-provider";
import type { Song } from "@/types/song";

type HistoryItem = Song & {
  playCount: number;
  lastPlayedAt: string;
};

type HistoryPage = {
  total: number;
  items: HistoryItem[];
};

const timeFmt = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

function formatPlayedAt(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? iso : timeFmt.format(date);
}

export function ListeningHistoryView() {
  const { user, ready } = useAuth();
  const playQueue = usePlayer((state) => state.playQueue);
  const queryClient = useQueryClient();
  const [authOpen, setAuthOpen] = useState(false);
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);

  const history = useQuery({
    queryKey: ["listening-history", user?.userId, page, size],
    enabled: ready && Boolean(user),
    queryFn: ({ signal }) =>
      getApi<HistoryPage>(`/v1/listening/history?pageNum=${page}&pageSize=${size}`, signal),
  });

  const removeOne = useMutation({
    mutationFn: (songId: number) => apiClient.delete(`/v1/listening/history/${songId}`),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["listening-history"] });
    },
  });

  const clearAll = useMutation({
    mutationFn: () => apiClient.delete("/v1/listening/history"),
    onSuccess: async () => {
      setPage(1);
      await queryClient.invalidateQueries({ queryKey: ["listening-history"] });
    },
  });

  if (!ready) {
    return (
      <div role="status" className="flex min-h-64 items-center justify-center gap-3 text-muted-foreground">
        <LoaderCircle className="animate-spin" size={20} />
        正在加载播放历史...
      </div>
    );
  }

  if (!user) {
    return (
      <section className="mx-auto max-w-2xl rounded-2xl border bg-card px-6 py-16 text-center shadow-paper">
        {authOpen && <AuthDialog onClose={() => setAuthOpen(false)} />}
        <History className="mx-auto mb-4 text-primary" size={36} />
        <h1 className="font-serif-display text-2xl font-semibold">最近播放</h1>
        <p className="mt-2 text-sm text-muted-foreground">
          登录后自动记录你的听歌足迹，方便随时回顾与续听
        </p>
        <button
          type="button"
          onClick={() => setAuthOpen(true)}
          className="mt-6 rounded-full bg-primary px-6 py-2.5 text-sm font-medium text-white"
        >
          立即登录
        </button>
      </section>
    );
  }

  const items = history.data?.items ?? [];
  const total = history.data?.total ?? 0;

  return (
    <section aria-labelledby="history-title" className="mx-auto w-full max-w-6xl space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 id="history-title" className="font-serif-display text-3xl font-semibold">
            最近播放
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            共记录 {total} 首听过的歌曲，按最近播放时间倒序排列
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            disabled={!items.length}
            onClick={() => playQueue(items, items[0]?.songId)}
            className="inline-flex items-center gap-2 rounded-full bg-primary px-5 py-2 text-sm font-medium text-white disabled:opacity-40"
          >
            <Play size={15} /> 播放全部
          </button>
          <button
            type="button"
            disabled={!items.length || clearAll.isPending}
            onClick={() => clearAll.mutate()}
            className="inline-flex items-center gap-1.5 rounded-full border px-4 py-2 text-sm text-muted-foreground hover:border-destructive hover:text-destructive disabled:opacity-40"
          >
            <Trash2 size={14} /> 清空历史
          </button>
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border bg-card shadow-paper">
        {history.isPending ? (
          <div role="status" className="flex min-h-64 items-center justify-center gap-3 text-muted-foreground">
            <LoaderCircle className="animate-spin" size={20} />
            正在加载最近播放...
          </div>
        ) : history.isError ? (
          <div role="alert" className="flex min-h-64 flex-col items-center justify-center gap-3">
            <p>加载播放历史失败，请稍后重试</p>
            <button
              type="button"
              onClick={() => void history.refetch()}
              className="rounded-lg bg-primary px-4 py-2 text-sm text-white"
            >
              重新加载
            </button>
          </div>
        ) : !items.length ? (
          <div role="status" className="py-16 text-center text-sm text-muted-foreground">
            还没有播放记录，去曲库或推荐页听首歌吧
          </div>
        ) : (
          <SongTable
            songs={items}
            offset={(page - 1) * size}
            renderExtraActions={(song) => {
              const record = song as HistoryItem;
              return (
                <div className="ml-2 flex items-center gap-2">
                  <span
                    title={`最近播放：${formatPlayedAt(record.lastPlayedAt)}`}
                    className="hidden whitespace-nowrap rounded-full bg-muted px-2.5 py-0.5 text-xs text-muted-foreground lg:inline-block"
                  >
                    {record.playCount} 次 · {formatPlayedAt(record.lastPlayedAt)}
                  </span>
                  <button
                    type="button"
                    aria-label={`移除历史 ${song.songName}`}
                    disabled={removeOne.isPending}
                    onClick={() => removeOne.mutate(song.songId)}
                    className="rounded-lg p-2 text-muted-foreground hover:bg-muted hover:text-destructive"
                  >
                    <Trash2 size={15} />
                  </button>
                </div>
              );
            }}
          />
        )}
      </div>

      {total > size && (
        <Pagination
          label="历史分页"
          total={total}
          page={page}
          size={size}
          sizes={[20, 30, 50]}
          busy={history.isFetching}
          onPage={setPage}
          onSize={(value) => {
            setSize(value);
            setPage(1);
          }}
        />
      )}
    </section>
  );
}
