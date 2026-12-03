import { OverviewView } from "@/components/OverviewView";
import { loadOverview } from "@/lib/overview";
import { renderAtRequestTimeInApiMode } from "@/lib/render-mode";
import { pageFetcher } from "@/lib/snapshot";

// API mode reads the API at request time; snapshot mode (EVENTWEFT_DATA_MODE=snapshot) is prerendered from public/snapshot.
export default async function OverviewPage() {
  await renderAtRequestTimeInApiMode();
  const data = await loadOverview(pageFetcher());
  return <OverviewView data={data} />;
}
