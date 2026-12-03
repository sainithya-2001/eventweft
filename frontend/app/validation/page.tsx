import { ValidationView } from "@/components/validation/ValidationView";
import { renderAtRequestTimeInApiMode } from "@/lib/render-mode";
import { dataMode, pageFetcher } from "@/lib/snapshot";
import { loadValidationPage, parseParams } from "@/lib/validation";

import { verifyRun } from "./actions";

export const metadata = { title: "Simulation & Validation | EVENTWEFT" };

// The view state is in the URL, so this page renders per request in both modes. In snapshot mode there is no API to
// re-run against: the run records show the verify answers stored when the snapshot was exported.
export default async function ValidationPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  await renderAtRequestTimeInApiMode();
  const params = parseParams(await searchParams);
  const snapshot = dataMode() === "snapshot";
  const data = await loadValidationPage(params, pageFetcher(), undefined, undefined, { storedVerification: snapshot });
  return <ValidationView data={data} params={params} verify={snapshot ? undefined : verifyRun} />;
}
