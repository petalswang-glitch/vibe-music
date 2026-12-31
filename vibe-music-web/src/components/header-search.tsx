"use client";

import { useQuery } from "@tanstack/react-query";
import { Clock, Disc3, Flame, ListMusic, MicVocal, Search, X } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { HighlightText } from "@/components/highlight-text";
import { getApi } from "@/lib/api-client";
import {
  clearSearchHistory,
  pushSearchHistory,
  readSearchHistory,
  removeSearchHistoryItem,
  type HotSearchData,
  type SuggestData,
  type SuggestItem,
} from "@/lib/search-helpers";

export function HeaderSearch() {
  const params = useSearchParams();
  const query = params.get("q") ?? params.get("query") ?? "";
  return <SearchForm key={query} query={query} />;
}

function SearchForm({ query }: { query: string }) {
  const router = useRouter();
  const boxRef = useRef<HTMLDivElement>(null);
  const [draft, setDraft] = useState(query);
  const [debounced, setDebounced] = useState(query.trim());
  const [open, setOpen] = useState(false);
  const [history, setHistory] = useState<string[]>([]);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(draft.trim()), 280);
    return () => window.clearTimeout(timer);
  }, [draft]);

  useEffect(() => {
    function onPointerDown(event: MouseEvent) {
      if (boxRef.current && !boxRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, []);

  const suggest = useQuery({
    queryKey: ["search-suggest", debounced],
    queryFn: ({ signal }) =>
      getApi<SuggestData>(`/v1/search/suggest?q=${encodeURIComponent(debounced)}&limit=8`, signal),
    enabled: open && debounced.length > 0,
    staleTime: 30_000,
  });

  const hot = useQuery({
    queryKey: ["search-hot"],
    queryFn: ({ signal }) => getApi<HotSearchData>("/v1/search/hot?limit=10", signal),
    enabled: open && debounced.length === 0,
    staleTime: 60_000,
  });

  function navigateSearch(keyword: string) {
    const cleaned = keyword.trim();
    setOpen(false);
    if (!cleaned) {
      router.push("/search");
      return;
    }
    setDraft(cleaned);
    setHistory(pushSearchHistory(cleaned));
    router.push(`/search?${new URLSearchParams({ q: cleaned })}`);
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    navigateSearch(draft);
  }

  function pickSuggestion(item: SuggestItem) {
    setOpen(false);
    setHistory(pushSearchHistory(item.label));
    if (item.kind === "artist") {
      router.push(`/artist/${item.id}`);
    } else if (item.kind === "playlist") {
      router.push(`/playlist/${item.id}`);
    } else {
      setDraft(item.label);
      router.push(`/search?${new URLSearchParams({ q: item.label })}`);
    }
  }

  return (
    <div ref={boxRef} className="relative w-full min-w-0 sm:max-w-sm">
      <form
        role="search"
        onSubmit={submit}
        className="flex w-full min-w-0 items-center gap-2 rounded-full border bg-card px-3 py-2 focus-within:ring-2 focus-within:ring-primary/35"
      >
        <Search size={16} className="shrink-0 text-muted-foreground" aria-hidden="true" />
        <input
          aria-label="全站搜索歌曲、歌手、专辑、歌单"
          placeholder="搜索歌曲、歌手、专辑、歌单..."
          value={draft}
          onFocus={() => {
            setHistory(readSearchHistory());
            setOpen(true);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") setOpen(false);
          }}
          onChange={(e) => {
            setDraft(e.target.value);
            setOpen(true);
          }}
          className="min-w-0 flex-1 bg-transparent text-sm outline-none"
        />
        {draft && (
          <button
            type="button"
            aria-label="清空搜索词"
            onClick={() => {
              setDraft("");
              setDebounced("");
            }}
            className="rounded-full p-0.5 text-muted-foreground hover:bg-muted"
          >
            <X size={14} />
          </button>
        )}
        <button type="submit" className="shrink-0 text-sm font-medium text-primary">
          搜索
        </button>
      </form>

      {open && (
        <div className="absolute left-0 right-0 top-full z-50 mt-2 overflow-hidden rounded-xl border bg-card shadow-lg">
          {debounced.length > 0 ? (
            <div className="py-2">
              {suggest.data?.items.length ? (
                <ul>
                  {suggest.data.items.map((item) => (
                    <li key={`${item.kind}-${item.id}`}>
                      <button
                        type="button"
                        onClick={() => pickSuggestion(item)}
                        className="flex w-full items-center gap-3 px-4 py-2 text-left text-sm hover:bg-muted/60"
                      >
                        {item.kind === "artist" ? (
                          <MicVocal size={15} className="shrink-0 text-primary" />
                        ) : item.kind === "playlist" ? (
                          <ListMusic size={15} className="shrink-0 text-primary" />
                        ) : (
                          <Disc3 size={15} className="shrink-0 text-muted-foreground" />
                        )}
                        <span className="min-w-0 flex-1 truncate font-medium">
                          <HighlightText text={item.label} query={debounced} />
                        </span>
                        {item.subtitle && (
                          <span className="shrink-0 text-xs text-muted-foreground">
                            {item.subtitle}
                          </span>
                        )}
                      </button>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="px-4 py-2 text-xs text-muted-foreground">
                  {suggest.isPending ? "正在联想..." : "无直接联想，按回车查看完整搜索结果"}
                </p>
              )}
              <button
                type="button"
                onClick={() => navigateSearch(draft)}
                className="mt-1 flex w-full items-center gap-2 border-t px-4 py-2 text-left text-xs text-primary hover:bg-muted/50"
              >
                <Search size={13} />
                搜索“{debounced}”的全部结果
              </button>
            </div>
          ) : (
            <div className="space-y-3 p-4">
              {history.length > 0 && (
                <div>
                  <div className="mb-2 flex items-center justify-between text-xs text-muted-foreground">
                    <span className="flex items-center gap-1 font-medium">
                      <Clock size={12} /> 最近搜索
                    </span>
                    <button
                      type="button"
                      onClick={() => setHistory(clearSearchHistory())}
                      className="hover:text-foreground"
                    >
                      清空
                    </button>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {history.map((term) => (
                      <span
                        key={term}
                        className="inline-flex items-center gap-1 rounded-full bg-muted px-2.5 py-1 text-xs"
                      >
                        <button type="button" onClick={() => navigateSearch(term)}>
                          {term}
                        </button>
                        <button
                          type="button"
                          aria-label={`删除历史 ${term}`}
                          onClick={() => setHistory(removeSearchHistoryItem(term))}
                          className="text-muted-foreground hover:text-foreground"
                        >
                          <X size={11} />
                        </button>
                      </span>
                    ))}
                  </div>
                </div>
              )}
              <div>
                <p className="mb-2 flex items-center gap-1 text-xs font-medium text-muted-foreground">
                  <Flame size={12} className="text-primary" /> 热门搜索
                </p>
                {hot.data?.items.length ? (
                  <div className="flex flex-wrap gap-1.5">
                    {hot.data.items.map((item) => (
                      <button
                        key={item.keyword}
                        type="button"
                        onClick={() => navigateSearch(item.keyword)}
                        className="rounded-full border px-2.5 py-1 text-xs hover:border-primary hover:text-primary"
                      >
                        {item.keyword}
                      </button>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground">输入歌名、歌手、专辑或流派开始搜索</p>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
