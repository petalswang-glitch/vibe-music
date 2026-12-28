"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ListPlus, LoaderCircle, Plus, X } from "lucide-react";
import { AuthDialog } from "@/components/auth-dialog";
import { getApi, postApi } from "@/lib/api-client";
import { authError, useAuth } from "@/providers/auth-provider";

type OwnedPlaylist = {
  playlistId: number;
  title: string;
  visibility: "public" | "private";
  songCount: number;
};

export function AddToPlaylistButton({
  songId,
  songName,
}: {
  songId: number;
  songName: string;
}) {
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const [authOpen, setAuthOpen] = useState(false);

  return (
    <>
      <button
        type="button"
        aria-label={`将 ${songName} 添加到歌单`}
        title="添加到我的歌单"
        onDoubleClick={(event) => event.stopPropagation()}
        onClick={(event) => {
          event.stopPropagation();
          if (!user) {
            setAuthOpen(true);
            return;
          }
          setOpen(true);
        }}
        className="rounded-lg p-2 hover:bg-muted"
      >
        <ListPlus size={17} />
      </button>
      {authOpen && <AuthDialog onClose={() => setAuthOpen(false)} />}
      {open && (
        <AddToPlaylistDialog
          songId={songId}
          songName={songName}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

function AddToPlaylistDialog({
  songId,
  songName,
  onClose,
}: {
  songId: number;
  songName: string;
  onClose: () => void;
}) {
  const { user } = useAuth();
  const client = useQueryClient();
  const dialog = useRef<HTMLDialogElement>(null);
  const [newTitle, setNewTitle] = useState("");
  const [feedback, setFeedback] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  useEffect(() => {
    const el = dialog.current;
    el?.showModal();
    return () => el?.close();
  }, []);

  const list = useQuery({
    queryKey: ["my-playlists", user?.userId],
    enabled: Boolean(user),
    queryFn: ({ signal }) => getApi<OwnedPlaylist[]>("/v1/playlists/mine", signal),
  });

  const addMutation = useMutation({
    mutationFn: (playlistId: number) =>
      postApi(`/v1/playlists/${playlistId}/tracks`, { songId }),
    onSuccess: async () => {
      setFeedback({ kind: "ok", text: "已添加到歌单" });
      await Promise.all([
        client.invalidateQueries({ queryKey: ["my-playlists", user?.userId] }),
        client.invalidateQueries({ queryKey: ["playlist", "detail"] }),
      ]);
    },
    onError: (cause) =>
      setFeedback({ kind: "err", text: authError(cause, "添加失败，可能已在歌单中") }),
  });

  const createAndAdd = useMutation({
    mutationFn: async () => {
      const created = await postApi<OwnedPlaylist>("/v1/playlists", {
        title: newTitle.trim(),
        visibility: "public",
      });
      await postApi(`/v1/playlists/${created.playlistId}/tracks`, { songId });
      return created;
    },
    onSuccess: async (created) => {
      setNewTitle("");
      setFeedback({ kind: "ok", text: `已新建「${created.title}」并加入歌曲` });
      await Promise.all([
        client.invalidateQueries({ queryKey: ["my-playlists", user?.userId] }),
        client.invalidateQueries({ queryKey: ["playlist", "detail"] }),
      ]);
    },
    onError: (cause) =>
      setFeedback({ kind: "err", text: authError(cause, "创建歌单失败") }),
  });

  function handleCreate(event: FormEvent) {
    event.preventDefault();
    if (!newTitle.trim()) return;
    setFeedback(null);
    createAndAdd.mutate();
  }

  const busy = addMutation.isPending || createAndAdd.isPending;

  return (
    <dialog
      ref={dialog}
      aria-label="添加到我的歌单"
      onClick={(event) => {
        if (event.target === dialog.current && !busy) onClose();
      }}
      onCancel={(event) => {
        event.preventDefault();
        if (!busy) onClose();
      }}
      className="w-[calc(100%-2rem)] max-w-md rounded-2xl border bg-card p-5 text-foreground shadow-paper backdrop:bg-black/40"
    >
      <header className="mb-4 flex items-center justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-base font-semibold">添加到我的歌单</h2>
          <p className="mt-0.5 truncate text-xs text-muted-foreground">{songName}</p>
        </div>
        <button
          type="button"
          aria-label="关闭弹窗"
          disabled={busy}
          onClick={onClose}
          className="rounded-full p-1.5 hover:bg-muted disabled:opacity-40"
        >
          <X size={18} />
        </button>
      </header>

      <form onSubmit={handleCreate} className="mb-4 flex gap-2">
        <input
          maxLength={60}
          value={newTitle}
          disabled={busy}
          onChange={(e) => setNewTitle(e.target.value)}
          placeholder="快速新建歌单并加入..."
          className="min-w-0 flex-1 rounded-lg border bg-background px-3 py-2 text-sm outline-none focus:border-primary"
        />
        <button
          type="submit"
          disabled={!newTitle.trim() || busy}
          className="inline-flex shrink-0 items-center gap-1 rounded-lg bg-primary px-3 py-2 text-xs text-white disabled:opacity-40"
        >
          <Plus size={14} />
          新建
        </button>
      </form>

      {feedback && (
        <p
          role={feedback.kind === "err" ? "alert" : "status"}
          className={`mb-3 text-xs ${feedback.kind === "err" ? "text-destructive" : "text-primary"}`}
        >
          {feedback.text}
        </p>
      )}

      {list.isPending ? (
        <div className="flex items-center justify-center gap-2 py-8 text-sm text-muted-foreground">
          <LoaderCircle size={16} className="animate-spin" />
          加载歌单中...
        </div>
      ) : !list.data?.length ? (
        <p className="py-6 text-center text-xs text-muted-foreground">
          还没有歌单，直接在上方输入标题快速创建一个吧
        </p>
      ) : (
        <ul className="max-h-60 space-y-1.5 overflow-y-auto pr-1">
          {list.data.map((item) => (
            <li key={item.playlistId}>
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setFeedback(null);
                  addMutation.mutate(item.playlistId);
                }}
                className="flex w-full items-center justify-between gap-3 rounded-lg border px-3 py-2.5 text-left text-sm hover:bg-muted/60 disabled:opacity-40"
              >
                <span className="truncate font-medium">{item.title}</span>
                <span className="shrink-0 text-xs text-muted-foreground">
                  {item.visibility === "private" ? "私密 · " : ""}
                  {item.songCount} 首
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </dialog>
  );
}
