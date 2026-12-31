"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Disc3, LoaderCircle, Sparkles } from "lucide-react";
import { useState } from "react";
import { AuthDialog } from "@/components/auth-dialog";
import { CoverImage } from "@/components/cover-image";
import { getApi, postApi } from "@/lib/api-client";
import { viewerKey } from "@/lib/favorite-cache";
import { authError, useAuth } from "@/providers/auth-provider";

type DropItem = {
  dropId: number;
  albumId: number | null;
  title: string;
  subtitle: string | null;
  coverUrl: string | null;
  totalStock: number;
  remainingStock: number;
  startsAt: string;
  endsAt: string;
  claimedByMe: boolean;
};

type DropOrderItem = {
  orderId: number;
  orderNo: string;
  dropId: number;
  title: string;
  coverUrl: string | null;
  status: string;
  createdAt: string;
};

export function DropsView() {
  const { user, ready } = useAuth();
  const queryClient = useQueryClient();
  const [authOpen, setAuthOpen] = useState(false);
  const [tab, setTab] = useState<"all" | "mine">("all");
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const drops = useQuery({
    queryKey: ["digital-drops", viewerKey(user?.userId)],
    enabled: ready,
    queryFn: ({ signal }) => getApi<DropItem[]>("/v1/drops", signal),
  });

  const mine = useQuery({
    queryKey: ["digital-drops-mine", user?.userId],
    enabled: ready && Boolean(user) && tab === "mine",
    queryFn: ({ signal }) => getApi<DropOrderItem[]>("/v1/drops/mine", signal),
  });

  const claimMutation = useMutation({
    mutationFn: (dropId: number) =>
      postApi<{ orderNo: string; dropId: number; status: string }>(`/v1/drops/${dropId}/claim`, {}),
    onSuccess: async (data) => {
      setErrorMsg(null);
      setNotice(`抢领请求已受理，订单号：${data.orderNo}`);
      await queryClient.invalidateQueries({ queryKey: ["digital-drops"] });
      await queryClient.invalidateQueries({ queryKey: ["digital-drops-mine"] });
    },
    onError: (cause) => {
      setNotice(null);
      setErrorMsg(authError(cause, "抢领失败，请稍后重试"));
    },
  });

  return (
    <section aria-labelledby="drops-title" className="mx-auto w-full max-w-6xl space-y-6">
      {authOpen && <AuthDialog onClose={() => setAuthOpen(false)} />}
      <div className="flex flex-wrap items-end justify-between gap-4 border-b pb-4">
        <div>
          <p className="mb-1 flex items-center gap-1.5 text-xs font-semibold tracking-widest text-primary">
            <Sparkles size={13} /> LIMITED DIGITAL VINYL
          </p>
          <h1 id="drops-title" className="font-serif-display text-3xl font-semibold">
            限量数字黑胶
          </h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Redis Lua 原子预扣减 + 一人一单 + Streams 异步落库，杜绝超卖与重复领取
          </p>
        </div>
        <div className="flex gap-2">
          <button
            type="button"
            onClick={() => setTab("all")}
            className={`rounded-full px-4 py-1.5 text-sm ${tab === "all" ? "bg-primary text-white" : "border text-muted-foreground hover:bg-muted"}`}
          >
            全部活动
          </button>
          <button
            type="button"
            onClick={() => {
              if (!user) {
                setAuthOpen(true);
                return;
              }
              setTab("mine");
            }}
            className={`rounded-full px-4 py-1.5 text-sm ${tab === "mine" ? "bg-primary text-white" : "border text-muted-foreground hover:bg-muted"}`}
          >
            我的藏品
          </button>
        </div>
      </div>

      {notice && (
        <p role="status" className="rounded-xl border border-primary/40 bg-primary/5 px-4 py-3 text-sm text-primary">
          {notice}
        </p>
      )}
      {errorMsg && (
        <p role="alert" className="rounded-xl border border-destructive/40 bg-destructive/5 px-4 py-3 text-sm text-destructive">
          {errorMsg}
        </p>
      )}

      {tab === "all" ? (
        drops.isPending ? (
          <div role="status" className="flex min-h-56 items-center justify-center gap-2 text-muted-foreground">
            <LoaderCircle className="animate-spin" size={18} /> 正在加载限量活动...
          </div>
        ) : !drops.data?.length ? (
          <div className="rounded-xl border bg-card py-16 text-center text-sm text-muted-foreground">
            暂无限量数字黑胶活动
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {drops.data.map((item) => {
              const pct =
                item.totalStock > 0
                  ? Math.round((item.remainingStock / item.totalStock) * 100)
                  : 0;
              const soldOut = item.remainingStock <= 0;
              return (
                <article
                  key={item.dropId}
                  className="flex flex-col justify-between rounded-2xl border bg-card p-4 shadow-paper"
                >
                  <div>
                    <CoverImage src={item.coverUrl} alt={item.title} />
                    <h2 className="mt-4 text-lg font-semibold">{item.title}</h2>
                    {item.subtitle && (
                      <p className="mt-1 text-sm text-muted-foreground">{item.subtitle}</p>
                    )}
                  </div>
                  <div className="mt-4 space-y-3">
                    <div>
                      <div className="mb-1 flex justify-between text-xs text-muted-foreground">
                        <span>剩余库存</span>
                        <span className="tabular-nums">
                          {item.remainingStock} / {item.totalStock}
                        </span>
                      </div>
                      <div className="h-1.5 overflow-hidden rounded-full bg-muted">
                        <div className="h-full bg-primary" style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                    {item.claimedByMe ? (
                      <div className="flex items-center justify-center gap-1.5 rounded-full bg-primary/10 py-2 text-sm font-medium text-primary">
                        <CheckCircle2 size={16} /> 已领取
                      </div>
                    ) : (
                      <button
                        type="button"
                        disabled={soldOut || claimMutation.isPending}
                        onClick={() => {
                          if (!user) {
                            setAuthOpen(true);
                            return;
                          }
                          claimMutation.mutate(item.dropId);
                        }}
                        className="w-full rounded-full bg-primary py-2 text-sm font-medium text-white hover:opacity-90 disabled:opacity-40"
                      >
                        {soldOut ? "已抢光" : "立即抢领（每人限 1 份）"}
                      </button>
                    )}
                  </div>
                </article>
              );
            })}
          </div>
        )
      ) : mine.isPending ? (
        <div role="status" className="flex min-h-56 items-center justify-center gap-2 text-muted-foreground">
          <LoaderCircle className="animate-spin" size={18} /> 正在加载我的藏品...
        </div>
      ) : !mine.data?.length ? (
        <div className="rounded-xl border bg-card py-16 text-center text-sm text-muted-foreground">
          还没有领取过限量黑胶，去活动页抢一份吧
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {mine.data.map((order) => (
            <div key={order.orderId} className="flex items-center gap-4 rounded-xl border bg-card p-4">
              <div className="w-16 shrink-0">
                <CoverImage src={order.coverUrl} alt={order.title} />
              </div>
              <div className="min-w-0 flex-1">
                <p className="truncate font-medium">{order.title}</p>
                <p className="mt-1 truncate font-mono text-xs text-muted-foreground">
                  {order.orderNo}
                </p>
                <span className="mt-1.5 inline-flex items-center gap-1 rounded-full bg-primary/10 px-2 py-0.5 text-xs text-primary">
                  <Disc3 size={12} /> 已入库
                </span>
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
