import { ValidationView } from "@/components/validation/ValidationView";
import { loadValidationPage, parseParams } from "@/lib/validation";

import { verifyRun } from "./actions";

export const dynamic = "force-dynamic";
export const metadata = { title: "Simulation & Validation | EVENTWEFT" };

export default async function ValidationPage({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const params = parseParams(await searchParams);
  const data = await loadValidationPage(params);
  return <ValidationView data={data} params={params} verify={verifyRun} />;
}
