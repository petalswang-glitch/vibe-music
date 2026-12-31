import { Suspense } from "react";
import { SearchResultsView } from "@/components/search-results-view";

export default function SearchPage() {
  return (
    <Suspense fallback={<p role="status">正在加载搜索结果...</p>}>
      <SearchResultsView />
    </Suspense>
  );
}
