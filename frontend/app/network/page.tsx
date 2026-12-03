import { NetworkView } from "@/components/network/NetworkView";
import { loadNetworkPage, parseParams } from "@/lib/network";
import { renderAtRequestTimeInApiMode } from "@/lib/render-mode";
import { pageFetcher } from "@/lib/snapshot";

export const metadata = { title: "Dependency Network | EVENTWEFT" };

// The selected airport and tail are in the URL, so this page renders per request in both modes.
export default async function NetworkPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  await renderAtRequestTimeInApiMode();
  const params = parseParams(await searchParams);
  const data = await loadNetworkPage(params, pageFetcher());
  return <NetworkView data={data} params={params} />;
}
