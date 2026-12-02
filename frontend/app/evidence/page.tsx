import { EvidenceView } from "@/components/EvidenceView";
import { loadEvidence } from "@/lib/evidence";

export const dynamic = "force-dynamic";
export const metadata = { title: "Evidence & Timeline | EVENTWEFT" };

export default async function EvidencePage() {
  const data = await loadEvidence();
  return <EvidenceView data={data} />;
}
