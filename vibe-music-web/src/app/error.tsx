"use client";

import Link from "next/link";
import { AlertTriangle, RotateCcw } from "lucide-react";

export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  return (
    <section
      role="alert"
      className="mx-auto flex min-h-[60vh] max-w-lg flex-col items-center justify-center px-6 text-center"
    >
      <AlertTriangle size={40} className="mb-4 text-destructive" />
      <h1 className="font-serif-display text-2xl font-semibold">页面加载出现异常</h1>
      <p className="mt-2 text-sm text-muted-foreground">
        {error.message || "发生了未预期的错误，你可以点击重试或返回推荐首页。"}
      </p>
      <div className="mt-6 flex items-center gap-3">
        <button
          type="button"
          onClick={reset}
          className="inline-flex items-center gap-2 rounded-full bg-primary px-5 py-2 text-sm font-medium text-white"
        >
          <RotateCcw size={15} /> 重新加载
        </button>
        <Link
          href="/"
          className="rounded-full border px-5 py-2 text-sm text-muted-foreground hover:text-foreground"
        >
          返回首页
        </Link>
      </div>
    </section>
  );
}
