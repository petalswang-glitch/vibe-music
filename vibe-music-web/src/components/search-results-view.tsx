"use client";

import { useQuery } from "@tanstack/react-query";
import { Clock, Flame, LoaderCircle, Search } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState, type FormEvent } from "react";
import { CoverImage } from "@/components/cover-image";
import { HighlightText } from "@/components/highlight-text";
import { Pagination } from "@/components/pagination";
import { SongTable } from "@/components/song-table";
import { getApi } from "@/lib/api-client";
import { viewerKey } from "@/lib/favorite-cache";
import {
  clearSearchHistory,
  pushSearchHistory,
  readSearchHistory,
  type HotSearchData,
  type SearchSort,
  type SearchType,
  type UnifiedSearchData,
} from "@/lib/search-helpers";
import { useAuth } from "@/providers/auth-provider";

const TABS: { id: SearchType; label: string }[] = [
  { id: "all", label: "综合" },
  { id: "song", label: "单曲" },
  { id: "artist", label: "歌手" },
  { id: "album", label: "专辑" },
  { id: "playlist", label: "歌单" },
];

const SORTS: { id: SearchSort; label: string }[] = [
  { id: "relevance", label: "综合推荐" },
  { id: "pure", label: "纯相关性" },
  { id: "hot", label: "最热播放" },
  { id: "latest", label: "最新发布" },
];

function parseType(value: string | null): SearchType {
  return value === "song" || value === "artist" || value === "album" || value === "playlist"
    ? value
    : "all";
}

function parseSort(value: string | null): SearchSort {
  return value === "pure" || value === "hot" || value === "latest" ? value : "relevance";
}

export function SearchResultsView() {
  const params = useSearchParams();
  const q = (params.get("q") ?? params.get("query") ?? "").trim();
  const type = parseType(params.get("type"));
  const sort = parseSort(params.get("sort"));
  return <SearchResultsInner key={`${q}|${type}|${sort}`} q={q} type={type} sort={sort} />;
}

function SearchResultsInner({
  q,
  type,
  sort,
}: {
  q: string;
  type: SearchType;
  sort: SearchSort;
}) {
  const router = useRouter();
  const { user, ready } = useAuth();
  const [draft, setDraft] = useState(q);
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [history, setHistory] = useState<string[]>(() => readSearchHistory());

  function updateRoute(nextQ: string, nextType: SearchType, nextSort: SearchSort) {
    const cleaned = nextQ.trim();
    const qs = new URLSearchParams();
    if (cleaned) {
      qs.set("q", cleaned);
      setHistory(pushSearchHistory(cleaned));
    }
    if (nextType !== "all") qs.set("type", nextType);
    if (nextSort !== "relevance") qs.set("sort", nextSort);
    router.push(qs.toString() ? `/search?${qs.toString()}` : "/search");
  }

  function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setPage(1);
    updateRoute(draft, type, sort);
  }

  const search = useQuery({
    queryKey: ["unified-search", q, type, sort, page, size, viewerKey(user?.userId)],
    enabled: ready && q.length > 0,
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams({
        q,
        type,
        sort,
        pageNum: String(page),
        pageSize: String(size),
      });
      return getApi<UnifiedSearchData>(`/v1/search?${qs.toString()}`, signal);
    },
  });

  const hot = useQuery({
    queryKey: ["search-hot"],
    enabled: q.length === 0,
    queryFn: ({ signal }) => getApi<HotSearchData>("/v1/search/hot?limit=12", signal),
    staleTime: 60_000,
  });

  const data = search.data;
  const activeTotal =
    !data
      ? 0
      : type === "artist"
        ? data.artists.total
        : type === "album"
          ? data.albums.total
          : type === "playlist"
            ? data.playlists.total
            : data.songs.total;

  const hasAny =
    Boolean(data) &&
    (data!.songs.total > 0 ||
      data!.artists.total > 0 ||
      data!.albums.total > 0 ||
      data!.playlists.total > 0);

  return (
    <section aria-labelledby="search-title" className="mx-auto w-full max-w-6xl space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 id="search-title" className="font-serif-display text-3xl font-semibold">
            {q ? `搜索 “${q}”` : "全站搜索"}
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            支持歌名、歌手、合作歌手、专辑、流派与拼写容错搜索
          </p>
        </div>
        <form
          role="search"
          onSubmit={handleSubmit}
          className="flex w-full max-w-md items-center gap-2 rounded-full border bg-card px-4 py-2.5 shadow-paper focus-within:ring-2 focus-within:ring-primary/40"
        >
          <Search size={18} className="text-muted-foreground" aria-hidden="true" />
          <input
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            placeholder="试试输入 歌手 + 歌名..."
            className="min-w-0 flex-1 bg-transparent text-sm outline-none"
          />
          <button type="submit" className="shrink-0 text-sm font-medium text-primary">
            搜索
          </button>
        </form>
      </div>

      {!q ? (
        <div className="space-y-6 rounded-xl border bg-card p-6 shadow-paper">
          {history.length > 0 && (
            <div>
              <div className="mb-3 flex items-center justify-between text-sm">
                <span className="flex items-center gap-1.5 font-medium">
                  <Clock size={15} /> 最近搜索
                </span>
                <button
                  type="button"
                  onClick={() => setHistory(clearSearchHistory())}
                  className="text-xs text-muted-foreground hover:text-foreground"
                >
                  清空历史
                </button>
              </div>
              <div className="flex flex-wrap gap-2">
                {history.map((term) => (
                  <button
                    key={term}
                    type="button"
                    onClick={() => updateRoute(term, type, sort)}
                    className="rounded-full bg-muted px-3.5 py-1.5 text-sm hover:bg-primary/10 hover:text-primary"
                  >
                    {term}
                  </button>
                ))}
              </div>
            </div>
          )}
          <div>
            <p className="mb-3 flex items-center gap-1.5 text-sm font-medium">
              <Flame size={15} className="text-primary" /> 热门搜索
            </p>
            <div className="flex flex-wrap gap-2">
              {(hot.data?.items ?? []).map((item) => (
                <button
                  key={item.keyword}
                  type="button"
                  onClick={() => updateRoute(item.keyword, type, sort)}
                  className="rounded-full border px-3.5 py-1.5 text-sm hover:border-primary hover:text-primary"
                >
                  {item.keyword}
                </button>
              ))}
            </div>
          </div>
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3 border-b pb-3">
            <div role="tablist" aria-label="搜索分类" className="flex flex-wrap gap-1.5">
              {TABS.map((tab) => {
                const count =
                  !data || tab.id === "all"
                    ? null
                    : tab.id === "song"
                      ? data.songs.total
                      : tab.id === "artist"
                        ? data.artists.total
                        : tab.id === "album"
                          ? data.albums.total
                          : data.playlists.total;
                const active = type === tab.id;
                return (
                  <button
                    key={tab.id}
                    role="tab"
                    aria-selected={active}
                    onClick={() => {
                      setPage(1);
                      updateRoute(q, tab.id, sort);
                    }}
                    className={`rounded-full px-4 py-1.5 text-sm transition ${active ? "bg-primary text-white" : "text-muted-foreground hover:bg-muted"}`}
                  >
                    {tab.label}
                    {count !== null && count > 0 ? ` (${count})` : ""}
                  </button>
                );
              })}
            </div>

            {(type === "all" || type === "song") && (
              <div className="flex items-center gap-1.5 text-xs">
                <span className="text-muted-foreground">排序：</span>
                {SORTS.map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => {
                      setPage(1);
                      updateRoute(q, type, opt.id);
                    }}
                    className={`rounded-md px-2.5 py-1 ${sort === opt.id ? "bg-primary/15 font-medium text-primary" : "text-muted-foreground hover:bg-muted"}`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            )}
          </div>

          {search.isPending ? (
            <div role="status" className="flex min-h-56 items-center justify-center gap-3 text-muted-foreground">
              <LoaderCircle className="animate-spin" size={20} />
              正在搜索...
            </div>
          ) : search.isError ? (
            <div role="alert" className="flex min-h-56 flex-col items-center justify-center gap-3">
              <p>搜索暂时不可用，请稍后重试</p>
              <button
                type="button"
                onClick={() => void search.refetch()}
                className="rounded-lg bg-primary px-4 py-2 text-sm text-white"
              >
                重新加载
              </button>
            </div>
          ) : !hasAny ? (
            <div role="status" className="rounded-xl border bg-card py-16 text-center text-muted-foreground">
              未找到与 “{q}” 相关的歌曲、歌手、专辑或歌单
            </div>
          ) : (
            <div className="space-y-8">
              {(type === "all" || type === "artist") && data!.artists.items.length > 0 && (
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <h2 className="text-lg font-semibold">歌手</h2>
                    {type === "all" && data!.artists.total > data!.artists.items.length && (
                      <button
                        type="button"
                        onClick={() => updateRoute(q, "artist", sort)}
                        className="text-xs text-primary hover:underline"
                      >
                        查看全部 {data!.artists.total} 位歌手
                      </button>
                    )}
                  </div>
                  <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 md:grid-cols-6">
                    {data!.artists.items.map((artist) => (
                      <Link
                        key={artist.artistId}
                        href={`/artist/${artist.artistId}`}
                        className="group rounded-xl border bg-card p-3 text-center transition hover:border-primary/50"
                      >
                        <CoverImage src={artist.avatar} alt={artist.artistName} round />
                        <p className="mt-2.5 truncate text-sm font-medium group-hover:text-primary">
                          <HighlightText text={artist.artistName} query={q} />
                        </p>
                        {artist.area && (
                          <p className="truncate text-xs text-muted-foreground">{artist.area}</p>
                        )}
                      </Link>
                    ))}
                  </div>
                </div>
              )}

              {(type === "all" || type === "song") && data!.songs.items.length > 0 && (
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <h2 className="text-lg font-semibold">单曲 ({data!.songs.total})</h2>
                    {type === "all" && data!.songs.total > data!.songs.items.length && (
                      <button
                        type="button"
                        onClick={() => updateRoute(q, "song", sort)}
                        className="text-xs text-primary hover:underline"
                      >
                        查看全部单曲
                      </button>
                    )}
                  </div>
                  <div className="overflow-hidden rounded-xl border bg-card shadow-paper">
                    <SongTable
                      songs={data!.songs.items}
                      offset={(page - 1) * size}
                      highlightQuery={q}
                    />
                  </div>
                </div>
              )}

              {(type === "all" || type === "album") && data!.albums.items.length > 0 && (
                <div className="space-y-3">
                  <h2 className="text-lg font-semibold">专辑 ({data!.albums.total})</h2>
                  <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 md:grid-cols-6">
                    {data!.albums.items.map((album) => (
                      <button
                        key={album.albumId}
                        type="button"
                        onClick={() => updateRoute(album.title, "song", sort)}
                        className="group rounded-xl border bg-card p-3 text-left transition hover:border-primary/50"
                      >
                        <CoverImage src={album.coverUrl} alt={album.title} />
                        <p className="mt-2.5 truncate text-sm font-medium group-hover:text-primary">
                          <HighlightText text={album.title} query={q} />
                        </p>
                        <p className="truncate text-xs text-muted-foreground">
                          {album.artistName ?? "未知歌手"}
                        </p>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {(type === "all" || type === "playlist") && data!.playlists.items.length > 0 && (
                <div className="space-y-3">
                  <h2 className="text-lg font-semibold">歌单 ({data!.playlists.total})</h2>
                  <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 md:grid-cols-6">
                    {data!.playlists.items.map((pl) => (
                      <Link
                        key={pl.playlistId}
                        href={`/playlist/${pl.playlistId}`}
                        className="group rounded-xl border bg-card p-3 transition hover:border-primary/50"
                      >
                        <CoverImage src={pl.coverUrl} alt={pl.title} />
                        <p className="mt-2.5 truncate text-sm font-medium group-hover:text-primary">
                          <HighlightText text={pl.title} query={q} />
                        </p>
                        {pl.style && (
                          <p className="truncate text-xs text-muted-foreground">{pl.style}</p>
                        )}
                      </Link>
                    ))}
                  </div>
                </div>
              )}

              {activeTotal > size && (
                <Pagination
                  label="搜索分页"
                  total={activeTotal}
                  page={page}
                  size={size}
                  sizes={[20, 30, 50]}
                  busy={search.isFetching}
                  onPage={setPage}
                  onSize={(value) => {
                    setSize(value);
                    setPage(1);
                  }}
                />
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
