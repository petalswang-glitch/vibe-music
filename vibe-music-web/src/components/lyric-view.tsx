"use client";

import { useEffect, useMemo, useRef } from "react";
import { Music2 } from "lucide-react";
import { findActiveLyricIndex, parseLyrics } from "@/lib/lrc-parser";
import { formatDuration } from "@/lib/format-duration";

const USER_SCROLL_PAUSE_MS = 3000;

export function LyricView({
  lyric,
  currentTime,
  onSeek,
}: {
  lyric: string | null | undefined;
  currentTime: number;
  onSeek: (seconds: number) => void;
}) {
  const parsed = useMemo(() => parseLyrics(lyric), [lyric]);
  const containerRef = useRef<HTMLDivElement>(null);
  const lineRefs = useRef<(HTMLButtonElement | null)[]>([]);
  const pauseUntilRef = useRef(0);

  const activeIndex =
    parsed.mode === "synced" ? findActiveLyricIndex(parsed.lines, currentTime) : -1;

  useEffect(() => {
    lineRefs.current = [];
    pauseUntilRef.current = 0;
    if (containerRef.current) containerRef.current.scrollTop = 0;
  }, [lyric]);

  useEffect(() => {
    if (parsed.mode !== "synced" || activeIndex < 0) return;
    if (Date.now() < pauseUntilRef.current) return;
    const container = containerRef.current;
    const line = lineRefs.current[activeIndex];
    if (!container || !line) return;
    const top = line.offsetTop - container.clientHeight / 2 + line.clientHeight / 2;
    container.scrollTo({ top: Math.max(0, top), behavior: "smooth" });
  }, [activeIndex, parsed.mode]);

  function markManualScroll() {
    pauseUntilRef.current = Date.now() + USER_SCROLL_PAUSE_MS;
  }

  if (parsed.mode === "empty") {
    return (
      <div className="flex min-h-72 flex-col items-center justify-center rounded-xl border border-dashed px-6 py-12 text-center text-muted-foreground">
        <Music2 size={32} aria-hidden="true" className="mb-3 opacity-60" />
        <p className="text-sm font-medium">暂无歌词</p>
        <p className="mt-1 text-xs opacity-80">可以在管理端编辑歌曲时粘贴或导入 .lrc 歌词</p>
      </div>
    );
  }

  if (parsed.mode === "plain") {
    return (
      <div className="max-h-[60vh] overflow-y-auto rounded-xl border px-6 py-8">
        <p className="mb-4 text-xs text-muted-foreground">纯文本歌词（无时间轴）</p>
        <div className="space-y-3 text-base leading-relaxed text-foreground/90">
          {parsed.lines.map((line, index) => (
            <p key={`${index}-${line.text}`}>{line.text}</p>
          ))}
        </div>
      </div>
    );
  }

  return (
    <div
      ref={containerRef}
      onWheel={markManualScroll}
      onTouchMove={markManualScroll}
      onPointerDown={markManualScroll}
      aria-label="滚动歌词"
      className="relative max-h-[60vh] overflow-y-auto scroll-smooth rounded-xl border px-4 py-12"
    >
      <div className="flex flex-col gap-2">
        {parsed.lines.map((line, index) => {
          const active = index === activeIndex;
          return (
            <button
              key={`${line.time}-${index}`}
              ref={(el) => {
                lineRefs.current[index] = el;
              }}
              type="button"
              onClick={() => {
                pauseUntilRef.current = 0;
                onSeek(line.time);
              }}
              aria-current={active ? "true" : undefined}
              className={`group flex w-full items-center justify-between gap-4 rounded-lg px-4 py-2.5 text-left transition ${
                active
                  ? "bg-primary/10 text-lg font-semibold text-primary"
                  : "text-base text-muted-foreground hover:bg-muted/70 hover:text-foreground"
              }`}
            >
              <span className="min-w-0 flex-1 leading-relaxed">{line.text}</span>
              <span className="shrink-0 text-xs tabular-nums opacity-0 transition group-hover:opacity-70">
                {formatDuration(String(line.time))}
              </span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
