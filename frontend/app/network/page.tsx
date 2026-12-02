import { NetworkView } from "@/components/network/NetworkView";
import { loadNetworkPage, parseParams } from "@/lib/network";

export const dynamic = "force-dynamic";
export const metadata = { title: "Dependency Network | EVENTWEFT" };

export default async function NetworkPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = parseParams(await searchParams);
  const data = await loadNetworkPage(params);
  return <NetworkView data={data} params={params} />;
}
