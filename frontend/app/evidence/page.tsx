import { EvidenceView } from "@/components/EvidenceView";
import { loadEvidence } from "@/lib/evidence";
import { renderAtRequestTimeInApiMode } from "@/lib/render-mode";
import { pageFetcher } from "@/lib/snapshot";

export const metadata = { title: "Evidence & Timeline | EVENTWEFT" };

export default async function EvidencePage() {
  await renderAtRequestTimeInApiMode();
  const data = await loadEvidence(pageFetcher());
  return <EvidenceView data={data} />;
}
