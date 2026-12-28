"use client";

import Link from "next/link";
import { useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Globe, LoaderCircle, Lock, Plus, Trash2 } from "lucide-react";
import { AuthDialog } from "@/components/auth-dialog";
import { CoverImage } from "@/components/cover-image";
import { apiClient, getApi, postApi } from "@/lib/api-client";
import { authError, useAuth } from "@/providers/auth-provider";

type OwnedPlaylist = {
  playlistId: number;
  title: string;
  coverUrl: string | null;
  introduction: string | null;
  style: string | null;
  visibility: "public" | "private";
  isOfficial: boolean;
  songCount: number;
};

export function MyPlaylistsView() {
  const { user, ready } = useAuth();
  const client = useQueryClient();
  const [authOpen, setAuthOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [introduction, setIntroduction] = useState("");
  const [visibility, setVisibility] = useState<"public" | "private">("public");
  const [error, setError] = useState<string | null>(null);

  const list = useQuery({
    queryKey: ["my-playlists", user?.userId],
    enabled: ready && Boolean(user),
    queryFn: ({ signal }) => getApi<OwnedPlaylist[]>("/v1/playlists/mine", signal),
  });

  const createMutation = useMutation({
    mutationFn: () =>
      postApi<OwnedPlaylist>("/v1/playlists", {
        title: title.trim(),
        introduction: introduction.trim() || null,
        visibility,
      }),
    onSuccess: async () => {
      setTitle("");
      setIntroduction("");
      setVisibility("public");
      setError(null);
      await client.invalidateQueries({ queryKey: ["my-playlists", user?.userId] });
    },
    onError: (cause) => setError(authError(cause, "创建失败，请重试")),
  });

  const deleteMutation = useMutation({
    mutationFn: async (playlistId: number) => {
      const { data } = await apiClient.delete(`/v1/playlists/${playlistId}`);
      if (data.code !== 0) throw new Error(data.message);
    },
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ["my-playlists", user?.userId] });
    },
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (!title.trim()) {
      setError("请输入歌单标题");
      return;
    }
    createMutation.mutate();
  }

  if (!ready) {
    return (
      <div role="status" className="flex min-h-48 items-center justify-center gap-2 text-muted-foreground">
        <LoaderCircle size={18} className="animate-spin" />
        正在加载...
      </div>
    );
  }

  if (!user) {
    return (
      <section className="mx-auto max-w-xl rounded-xl border bg-card p-10 text-center">
        <h1 className="font-serif-display text-2xl font-semibold">我的歌单</h1>
        <p className="mt-2 text-sm text-muted-foreground">登录后即可创建并管理自己的公开或私密歌单</p>
        <button
          type="button"
          onClick={() => setAuthOpen(true)}
          className="mt-6 rounded-full bg-primary px-6 py-2 text-sm text-white"
        >
          立即登录
        </button>
        {authOpen && <AuthDialog onClose={() => setAuthOpen(false)} />}
      </section>
    );
  }

  const playlists = list.data ?? [];

  return (
    <section className="mx-auto max-w-5xl space-y-8">
      <header>
        <h1 className="font-serif-display text-3xl font-semibold">我的歌单</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          支持创建公开/私密歌单（最多 50 个），在歌单内自定义排序
        </p>
      </header>

      <form onSubmit={submit} className="grid gap-4 rounded-xl border bg-card p-5 sm:grid-cols-2">
        <label className="text-sm">
          歌单标题
          <input
            required
            maxLength={60}
            value={title}
            onChange={(e) => {
              setTitle(e.target.value);
              setError(null);
            }}
            placeholder="例如：深夜加班轻音乐"
            className="mt-1.5 w-full rounded-md border bg-background px-3 py-2 outline-none focus:border-primary"
          />
        </label>
        <label className="text-sm">
          可见性
          <select
            value={visibility}
            onChange={(e) => setVisibility(e.target.value as "public" | "private")}
            className="mt-1.5 w-full rounded-md border bg-background px-3 py-2 outline-none focus:border-primary"
          >
            <option value="public">公开（所有人可见）</option>
            <option value="private">私密（仅自己可见）</option>
          </select>
        </label>
        <label className="text-sm sm:col-span-2">
          简介（可选）
          <input
            maxLength={500}
            value={introduction}
            onChange={(e) => setIntroduction(e.target.value)}
            placeholder="简单描述一下这个歌单的氛围"
            className="mt-1.5 w-full rounded-md border bg-background px-3 py-2 outline-none focus:border-primary"
          />
        </label>
        {error && (
          <p role="alert" className="text-sm text-destructive sm:col-span-2">
            {error}
          </p>
        )}
        <div className="sm:col-span-2">
          <button
            type="submit"
            disabled={createMutation.isPending || !title.trim()}
            className="inline-flex items-center gap-2 rounded-full bg-primary px-5 py-2 text-sm text-white disabled:opacity-40"
          >
            {createMutation.isPending ? (
              <LoaderCircle size={15} className="animate-spin" />
            ) : (
              <Plus size={15} />
            )}
            新建歌单
          </button>
        </div>
      </form>

      {list.isPending ? (
        <p role="status" className="py-10 text-center text-sm text-muted-foreground">
          正在加载歌单...
        </p>
      ) : !playlists.length ? (
        <p className="rounded-xl border border-dashed py-14 text-center text-sm text-muted-foreground">
          还没有自建歌单，在上方创建一个吧
        </p>
      ) : (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {playlists.map((item) => (
            <article key={item.playlistId} className="flex flex-col overflow-hidden rounded-xl border bg-card">
              <Link href={`/playlist/${item.playlistId}`} className="flex items-center gap-4 p-4 hover:bg-muted/40">
                <div className="w-16 shrink-0">
                  <CoverImage src={item.coverUrl} alt={item.title} />
                </div>
                <div className="min-w-0 flex-1">
                  <h2 className="truncate font-medium">{item.title}</h2>
                  <p className="mt-1 flex items-center gap-1.5 text-xs text-muted-foreground">
                    {item.visibility === "private" ? <Lock size={12} /> : <Globe size={12} />}
                    {item.visibility === "private" ? "私密" : "公开"} · {item.songCount} 首
                  </p>
                </div>
              </Link>
              <div className="flex items-center justify-end border-t px-4 py-2">
                <button
                  type="button"
                  disabled={deleteMutation.isPending}
                  onClick={() => deleteMutation.mutate(item.playlistId)}
                  className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-destructive disabled:opacity-40"
                >
                  <Trash2 size={13} />
                  删除
                </button>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
}
