"use client";

import { useQuery } from "@tanstack/react-query";
import { Calendar, Disc3, LoaderCircle, Play } from "lucide-react";
import Link from "next/link";
import { CoverImage } from "@/components/cover-image";
import { SongTable } from "@/components/song-table";
import { getApi } from "@/lib/api-client";
import { viewerKey } from "@/lib/favorite-cache";
import { useAuth } from "@/providers/auth-provider";
import { usePlayer } from "@/providers/player-provider";
import type { Song } from "@/types/song";

type AlbumDetail = {
  albumId: number;
  title: string;
  artistId: number | null;
  artistName: string | null;
  coverUrl: string | null;
  releaseDate: string | null;
  introduction: string | null;
  songs: Song[];
};

export function AlbumDetailView({ id }: { id: string }) {
  const { user, ready } = useAuth();
  const playQueue = usePlayer((state) => state.playQueue);

  const album = useQuery({
    queryKey: ["album", "detail", id, viewerKey(user?.userId)],
    enabled: ready && /^\d+$/.test(id),
    queryFn: ({ signal }) => getApi<AlbumDetail>(`/v1/albums/${id}`, signal),
  });

  if (!/^\d+$/.test(id)) {
    return (
      <div role="alert" className="py-16 text-center text-muted-foreground">
        无效的专辑 ID
      </div>
    );
  }

  if (album.isPending) {
    return (
      <div role="status" className="flex min-h-64 items-center justify-center gap-3 text-muted-foreground">
        <LoaderCircle className="animate-spin" size={20} />
        正在加载专辑详情...
      </div>
    );
  }

  if (album.isError || !album.data) {
    return (
      <div role="alert" className="flex min-h-64 flex-col items-center justify-center gap-4">
        <p className="text-muted-foreground">专辑不存在或暂时无法加载</p>
        <Link href="/library" className="rounded-lg bg-primary px-5 py-2 text-sm text-white">
          返回曲库
        </Link>
      </div>
    );
  }

  const data = album.data;

  return (
    <section aria-labelledby="album-title" className="mx-auto w-full max-w-6xl space-y-8">
      <div className="flex flex-col gap-6 rounded-2xl border bg-card p-6 shadow-paper sm:flex-row sm:items-center">
        <div className="w-44 shrink-0 sm:w-52">
          <CoverImage src={data.coverUrl} alt={data.title} />
        </div>
        <div className="min-w-0 flex-1 space-y-3">
          <span className="inline-flex items-center gap-1.5 rounded-full bg-primary/10 px-3 py-1 text-xs font-medium text-primary">
            <Disc3 size={13} /> 专辑
          </span>
          <h1 id="album-title" className="font-serif-display text-3xl font-semibold">
            {data.title}
          </h1>
          <div className="flex flex-wrap items-center gap-4 text-sm text-muted-foreground">
            {data.artistId && data.artistName ? (
              <Link href={`/artist/${data.artistId}`} className="font-medium text-foreground hover:text-primary">
                {data.artistName}
              </Link>
            ) : (
              <span>{data.artistName ?? "未知歌手"}</span>
            )}
            {data.releaseDate && (
              <span className="inline-flex items-center gap-1">
                <Calendar size={14} /> 发行日期：{data.releaseDate}
              </span>
            )}
            <span>共 {data.songs.length} 首曲目</span>
          </div>
          {data.introduction && (
            <p className="max-w-2xl text-sm leading-relaxed text-muted-foreground">
              {data.introduction}
            </p>
          )}
          <div className="pt-2">
            <button
              type="button"
              disabled={!data.songs.length}
              onClick={() => playQueue(data.songs, data.songs[0]?.songId)}
              className="inline-flex items-center gap-2 rounded-full bg-primary px-6 py-2.5 text-sm font-medium text-white shadow-sm hover:opacity-90 disabled:opacity-40"
            >
              <Play size={16} /> 播放全部
            </button>
          </div>
        </div>
      </div>

      <div className="overflow-hidden rounded-xl border bg-card shadow-paper">
        <SongTable songs={data.songs} />
      </div>
    </section>
  );
}
