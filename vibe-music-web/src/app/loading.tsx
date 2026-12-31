import { LoaderCircle } from "lucide-react";

export default function GlobalLoading() {
  return (
    <div
      role="status"
      className="flex min-h-[50vh] items-center justify-center gap-3 text-sm text-muted-foreground"
    >
      <LoaderCircle size={20} className="animate-spin text-primary" />
      正在加载页面内容...
    </div>
  );
}
