"use client";

import { splitHighlightParts } from "@/lib/search-helpers";

export function HighlightText({
  text,
  query,
}: {
  text: string;
  query?: string;
}) {
  if (!query?.trim()) return <>{text}</>;
  const parts = splitHighlightParts(text, query);
  return (
    <>
      {parts.map((part, idx) =>
        part.match ? (
          <mark
            key={`${idx}-${part.text}`}
            className="rounded bg-primary/15 px-0.5 text-primary"
          >
            {part.text}
          </mark>
        ) : (
          <span key={`${idx}-${part.text}`}>{part.text}</span>
        ),
      )}
    </>
  );
}
