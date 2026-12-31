"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarCheck2 } from "lucide-react";
import { getApi, postApi } from "@/lib/api-client";
import { useAuth } from "@/providers/auth-provider";

type CheckinStats = {
  signedToday: boolean;
  streakDays: number;
  monthTotal: number;
  month: string;
};

export function CheckinPill() {
  const { user, ready } = useAuth();
  const queryClient = useQueryClient();

  const stats = useQuery({
    queryKey: ["checkin-stats", user?.userId],
    enabled: ready && Boolean(user),
    queryFn: ({ signal }) => getApi<CheckinStats>("/v1/checkin/stats", signal),
  });

  const checkin = useMutation({
    mutationFn: () => postApi<CheckinStats>("/v1/checkin", {}),
    onSuccess: (data) => {
      queryClient.setQueryData(["checkin-stats", user?.userId], data);
    },
  });

  if (!user) return null;
  const data = stats.data;
  const signed = Boolean(data?.signedToday);

  return (
    <button
      type="button"
      disabled={signed || checkin.isPending}
      onClick={() => checkin.mutate()}
      className={`inline-flex items-center gap-1.5 rounded-full px-3.5 py-1.5 text-xs font-medium transition ${
        signed
          ? "bg-primary/10 text-primary"
          : "bg-primary text-white hover:opacity-90 disabled:opacity-50"
      }`}
    >
      <CalendarCheck2 size={14} />
      {signed ? `已连签 ${data?.streakDays ?? 1} 天` : "每日听歌签到"}
    </button>
  );
}
