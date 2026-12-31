"use client";

import { useQuery } from "@tanstack/react-query";
import { LoaderCircle, RefreshCw, ShieldCheck } from "lucide-react";
import { useState, type FormEvent } from "react";
import { Pagination } from "@/components/pagination";
import { adminGet } from "@/lib/admin-api";

type AuditLogItem = {
  id: number;
  actorAdminId: number | null;
  actorUsername: string | null;
  action: string;
  targetType: string;
  targetId: number | null;
  detail: Record<string, unknown> | null;
  createdAt: string;
};

type AuditLogPage = {
  total: number;
  items: AuditLogItem[];
};

const TARGET_TYPES = [
  { value: "", label: "全部对象" },
  { value: "song", label: "歌曲" },
  { value: "artist", label: "歌手" },
  { value: "playlist", label: "歌单" },
  { value: "user", label: "用户" },
  { value: "banner", label: "轮播图" },
];

const fmt = new Intl.DateTimeFormat("zh-CN", {
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

export function AdminAuditLogs() {
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [targetType, setTargetType] = useState("");
  const [actionDraft, setActionDraft] = useState("");
  const [actionFilter, setActionFilter] = useState("");

  const logs = useQuery({
    queryKey: ["admin-audit-logs", page, size, targetType, actionFilter],
    queryFn: ({ signal }) => {
      const qs = new URLSearchParams({ pageNum: String(page), pageSize: String(size) });
      if (targetType) qs.set("targetType", targetType);
      if (actionFilter) qs.set("action", actionFilter);
      return adminGet<AuditLogPage>(`/admin/auditLogs?${qs.toString()}`, signal);
    },
  });

  function applyFilter(event: FormEvent) {
    event.preventDefault();
    setPage(1);
    setActionFilter(actionDraft.trim());
  }

  const items = logs.data?.items ?? [];
  const total = logs.data?.total ?? 0;

  return (
    <section className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <ShieldCheck size={20} className="text-primary" />
          <h1 className="text-xl font-semibold">操作审计日志</h1>
          <span className="text-xs text-muted-foreground">共 {total} 条记录</span>
        </div>
        <form onSubmit={applyFilter} className="flex flex-wrap items-center gap-2 text-sm">
          <select
            aria-label="按目标类型筛选"
            value={targetType}
            onChange={(e) => {
              setTargetType(e.target.value);
              setPage(1);
            }}
            className="rounded-lg border bg-card px-3 py-1.5 outline-none"
          >
            {TARGET_TYPES.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          <input
            aria-label="按动作关键词筛选"
            value={actionDraft}
            onChange={(e) => setActionDraft(e.target.value)}
            placeholder="筛选动作如 delete / update..."
            className="w-48 rounded-lg border bg-card px-3 py-1.5 outline-none"
          />
          <button type="submit" className="rounded-lg bg-primary px-4 py-1.5 text-white">
            筛选
          </button>
          <button
            type="button"
            aria-label="刷新审计日志"
            onClick={() => void logs.refetch()}
            className="rounded-lg border p-2 hover:bg-muted"
          >
            <RefreshCw size={15} />
          </button>
        </form>
      </div>

      <div className="overflow-hidden rounded-xl border bg-card">
        {logs.isPending ? (
          <div role="status" className="flex min-h-56 items-center justify-center gap-2 text-muted-foreground">
            <LoaderCircle className="animate-spin" size={18} />
            正在加载审计日志...
          </div>
        ) : logs.isError ? (
          <div role="alert" className="py-16 text-center text-sm text-destructive">
            审计日志加载失败，请重试
          </div>
        ) : !items.length ? (
          <div role="status" className="py-16 text-center text-sm text-muted-foreground">
            暂无符合条件的审计日志
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-left text-sm">
              <thead className="border-b bg-muted/40 text-xs text-muted-foreground">
                <tr>
                  <th className="px-4 py-3">时间</th>
                  <th className="px-4 py-3">操作人</th>
                  <th className="px-4 py-3">动作</th>
                  <th className="px-4 py-3">目标对象</th>
                  <th className="px-4 py-3">详情</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id} className="border-b last:border-0 hover:bg-muted/30">
                    <td className="whitespace-nowrap px-4 py-3 text-xs tabular-nums text-muted-foreground">
                      {fmt.format(new Date(item.createdAt))}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 font-medium">
                      {item.actorUsername ?? (item.actorAdminId ? `管理员 #${item.actorAdminId}` : "系统")}
                    </td>
                    <td className="whitespace-nowrap px-4 py-3">
                      <span className="rounded bg-primary/10 px-2 py-0.5 font-mono text-xs text-primary">
                        {item.action}
                      </span>
                    </td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-muted-foreground">
                      {item.targetType}
                      {item.targetId !== null ? ` #${item.targetId}` : ""}
                    </td>
                    <td className="max-w-md truncate px-4 py-3 font-mono text-xs text-muted-foreground">
                      {item.detail ? JSON.stringify(item.detail) : "—"}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {total > size && (
        <Pagination
          label="审计日志分页"
          total={total}
          page={page}
          size={size}
          sizes={[20, 50, 100]}
          busy={logs.isFetching}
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
