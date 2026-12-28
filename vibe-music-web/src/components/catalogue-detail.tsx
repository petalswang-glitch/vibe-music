"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, LoaderCircle, Lock, Play, Trash2 } from "lucide-react";
import { useState } from "react";

import { CoverImage } from "@/components/cover-image";
import { apiClient, getApi } from "@/lib/api-client";
import { SongTable } from "@/components/song-table";
import type { ArtistDetail, PlaylistDetail } from "@/types/catalogue";
import type { Song } from "@/types/song";
import { usePlayer } from "@/providers/player-provider";
import { useAuth } from "@/providers/auth-provider";
import { viewerKey } from "@/lib/favorite-cache";
import { FavoriteButton } from "@/components/favorite-button";
import { CommunityComments } from "@/components/community-comments";

export function DetailSongs({
  songs,
  renderExtraActions,
}: {
  songs: Song[];
  renderExtraActions?: (song: Song, index: number) => React.ReactNode;
}) {
  return (
    <div className="overflow-hidden rounded-xl border bg-card shadow-paper">
      <SongTable songs={songs} renderExtraActions={renderExtraActions} />
    </div>
  );
}

export function CatalogueDetail({
  kind,
  id,
}: {
  kind: "artist" | "playlist";
  id: number;
}) {
  const { user, ready } = useAuth();
  const queryClient = useQueryClient();
  const playQueue = usePlayer((state) => state.playQueue);
  const [tab, setTab] = useState<"songs" | "comments">("songs");
  const removeTrack = useMutation({
    mutationFn: async (songId: number) => {
      const { data } = await apiClient.delete(`/v1/playlists/${id}/tracks/${songId}`);
      if (data.code !== 0) throw new Error(data.message);
    },
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["playlist", "detail", id] }),
        queryClient.invalidateQueries({ queryKey: ["my-playlists"] }),
      ]);
    },
  });
  const reorderTracks = useMutation({
    mutationFn: async (songIds: number[]) => {
      const { data } = await apiClient.patch(`/v1/playlists/${id}/tracks/order`, { songIds });
      if (data.code !== 0) throw new Error(data.message);
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: ["playlist", "detail", id] });
    },
  });
  const result = useQuery({
    queryKey: [kind, "detail", id, viewerKey(user?.userId)],
    enabled: ready,
    queryFn: ({ signal }) =>
      getApi<ArtistDetail | PlaylistDetail | null>(
        kind === "artist"
          ? `/artist/getArtistDetail/${id}`
          : `/playlist/getPlaylistDetail/${id}`,
        signal,
      ),
  });
  if (result.isPending)
    return (
      <div
        role="status"
        className="flex min-h-64 items-center justify-center gap-3 text-muted-foreground"
      >
        <LoaderCircle size={20} className="animate-spin" />
        正在加载...
      </div>
    );
  if (result.isError)
    return (
      <div
        role="alert"
        className="flex min-h-64 flex-col items-center justify-center gap-4"
      >
        <p>暂时无法加载详情</p>
        <button
          onClick={() => void result.refetch()}
          className="rounded-lg bg-primary px-5 py-2 text-sm text-white"
        >
          重新加载
        </button>
      </div>
    );
  const info = result.data;
  if (!info)
    return (
      <p className="py-20 text-center text-muted-foreground">未找到相关内容</p>
    );
  const artist = "artistId" in info;
  const name = artist ? info.artistName : info.title;
  const comments = artist
    ? []
    : [...info.comments].sort(
        (left, right) => right.commentId - left.commentId,
      );

  return (
    <section className="mx-auto max-w-6xl">
      <header className="mb-9 flex flex-col items-center gap-8 sm:flex-row sm:items-start">
        <div className="w-48 shrink-0">
          <CoverImage
            src={artist ? info.avatar : info.coverUrl}
            alt={name}
            round={artist}
          />
        </div>
        <div className="min-w-0 flex-1 text-center sm:text-left">
          <h1 className="flex flex-wrap items-center justify-center gap-2 font-serif-display text-3xl font-semibold sm:justify-start">
            {name}
            {!artist && info.visibility === "private" && (
              <span className="inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 font-sans text-xs font-normal text-muted-foreground">
                <Lock size={12} />
                私密
              </span>
            )}
          </h1>
          {artist && (
            <p className="mt-3 text-sm text-muted-foreground">
              {info.area ?? "未知地区"}
              {info.birth ? ` · ${info.birth}` : ""}
            </p>
          )}
          <p className="mt-4 whitespace-pre-wrap text-sm leading-7 text-muted-foreground">
            {info.introduction || "暂无简介"}
          </p>
          <p className="mt-4 text-sm text-muted-foreground">
            {info.songs.length} 首歌曲
          </p>
          {!artist && (
            <button
              disabled={!info.songs.length}
              onClick={() => playQueue(info.songs)}
              className="mt-5 inline-flex items-center gap-2 rounded-full bg-primary px-5 py-2 text-sm text-white disabled:opacity-30"
            >
              <Play size={16} />
              播放全部
            </button>
          )}
          {!artist && (
            <FavoriteButton
              kind="playlist"
              id={info.playlistId}
              name={info.title}
              likeStatus={info.likeStatus}
            />
          )}
        </div>
      </header>
      {artist ? (
        <h2 className="mb-5 text-xl font-semibold">歌曲</h2>
      ) : (
        <div
          role="tablist"
          aria-label="歌单内容"
          className="mb-5 flex gap-6 border-b"
        >
          <button
            id="playlist-songs-tab"
            role="tab"
            aria-selected={tab === "songs"}
            aria-controls="playlist-songs-panel"
            onClick={() => setTab("songs")}
            className={`border-b-2 py-3 text-sm ${tab === "songs" ? "border-primary text-primary" : "border-transparent text-muted-foreground"}`}
          >
            歌曲列表
          </button>
          <button
            id="playlist-comments-tab"
            role="tab"
            aria-selected={tab === "comments"}
            aria-controls="playlist-comments-panel"
            onClick={() => setTab("comments")}
            className={`border-b-2 py-3 text-sm ${tab === "comments" ? "border-primary text-primary" : "border-transparent text-muted-foreground"}`}
          >
            评论（{comments.length}）
          </button>
        </div>
      )}
      {(artist || tab === "songs") && (
        <div
          id="playlist-songs-panel"
          role={artist ? undefined : "tabpanel"}
          aria-labelledby={artist ? undefined : "playlist-songs-tab"}
        >
          <DetailSongs
            songs={info.songs}
            renderExtraActions={
              !artist && info.isOwner
                ? (track, index) => (
                    <>
                      <button
                        type="button"
                        aria-label={`上移 ${track.songName}`}
                        title="上移"
                        disabled={index === 0 || reorderTracks.isPending}
                        onClick={() => {
                          const ids = info.songs.map((s) => s.songId);
                          [ids[index - 1], ids[index]] = [ids[index], ids[index - 1]];
                          reorderTracks.mutate(ids);
                        }}
                        className="rounded-lg p-2 hover:bg-muted disabled:opacity-30"
                      >
                        <ArrowUp size={15} />
                      </button>
                      <button
                        type="button"
                        aria-label={`下移 ${track.songName}`}
                        title="下移"
                        disabled={index === info.songs.length - 1 || reorderTracks.isPending}
                        onClick={() => {
                          const ids = info.songs.map((s) => s.songId);
                          [ids[index], ids[index + 1]] = [ids[index + 1], ids[index]];
                          reorderTracks.mutate(ids);
                        }}
                        className="rounded-lg p-2 hover:bg-muted disabled:opacity-30"
                      >
                        <ArrowDown size={15} />
                      </button>
                      <button
                        type="button"
                        aria-label={`从歌单移除 ${track.songName}`}
                        title="移除"
                        disabled={removeTrack.isPending}
                        onClick={() => removeTrack.mutate(track.songId)}
                        className="rounded-lg p-2 hover:bg-muted hover:text-destructive disabled:opacity-30"
                      >
                        <Trash2 size={15} />
                      </button>
                    </>
                  )
                : undefined
            }
          />
        </div>
      )}
      {!artist && tab === "comments" && (
        <div
          id="playlist-comments-panel"
          role="tabpanel"
          aria-labelledby="playlist-comments-tab"
          className="rounded-xl border bg-card px-5 py-5"
        >
          <CommunityComments
            key={`playlist-${id}-${user?.userId ?? "anonymous"}`}
            kind="playlist"
            id={id}
            comments={comments}
            heading={false}
          />
        </div>
      )}
    </section>
  );
}
