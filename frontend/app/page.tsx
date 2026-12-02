import { OverviewView } from "@/components/OverviewView";
import { loadOverview } from "@/lib/overview";

// Always read the API at request time: nothing is fetched while building.
export const dynamic = "force-dynamic";

export default async function OverviewPage() {
  const data = await loadOverview();
  return <OverviewView data={data} />;
}
