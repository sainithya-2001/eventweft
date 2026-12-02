/** A fetcher that answers from the recorded API responses in test/fixtures/api. */
import type { Fetcher } from "@/lib/api";

import claims from "./fixtures/api/claims.json";
import incident from "./fixtures/api/incident.json";
import sources from "./fixtures/api/sources.json";
import timeline from "./fixtures/api/timeline.json";
import validation from "./fixtures/api/validation.json";

export const BASE = "http://api.test";
const RECORDED = [incident, sources, claims, timeline, validation];

export function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** Answers from the recordings; `override` replaces a path's answer. */
export function recordedFetcher(override: Record<string, Response> = {}): Fetcher {
  return async (input) => {
    const path = input.replace(BASE, "");
    if (path in override) return override[path]!;
    const hit = RECORDED.find((r) => r.url === path);
    return hit ? json(hit.status, hit.body) : json(404, { detail: `no recording for ${path}` });
  };
}
