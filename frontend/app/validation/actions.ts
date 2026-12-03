"use server";

/** Server actions for the Simulation & Validation view. They run on the Next.js server, so the browser never calls the API. */
import { apiPost, type ApiResult } from "@/lib/api";
import type { VerifyResult } from "@/lib/validation";

export async function verifyRun(runId: string): Promise<ApiResult<VerifyResult>> {
  if (!/^[A-Za-z0-9_-]{1,64}$/.test(runId)) return { kind: "error", path: "/runs/?/verify", status: 400, detail: "invalid run id" };
  return apiPost<VerifyResult>(`/runs/${encodeURIComponent(runId)}/verify`);
}