import { TraceView } from "@/components/trace/TraceView";
import { renderAtRequestTimeInApiMode } from "@/lib/render-mode";
import { pageFetcher } from "@/lib/snapshot";
import { loadTrace, parseTraceParams } from "@/lib/trace";

export const metadata = { title: "Trace a flight | EVENTWEFT" };

// The airport and flight are in the URL, so this page renders per request in both modes (like /network).
export default async function TracePage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  await renderAtRequestTimeInApiMode();
  const params = parseTraceParams(await searchParams);
  const data = await loadTrace(params, pageFetcher());
  return <TraceView data={data} />;
}
