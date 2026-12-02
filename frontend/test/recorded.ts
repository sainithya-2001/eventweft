/**
 * A fetcher that answers from the recorded API responses in test/fixtures/api (see scripts/record_frontend_fixtures.py).
 * The default answers are the fresh-clone recordings (committed files only). `full` holds the recordings made with the
 * run artifacts present, for overriding single paths.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";

import type { Fetcher } from "@/lib/api";

import claims from "./fixtures/api/claims.json";
import incident from "./fixtures/api/incident.json";
import sources from "./fixtures/api/sources.json";
import tailFull from "./fixtures/api/tail_full.json";
import timeline from "./fixtures/api/timeline.json";
import validation from "./fixtures/api/validation.json";

export interface Recording {
  url: string;
  status: number;
  body: unknown;
}

const DIR = join(__dirname, "fixtures", "api");

export function loadGz<T = unknown>(name: string): Recording & { body: T } {
  return JSON.parse(gunzipSync(readFileSync(join(DIR, `${name}.json.gz`))).toString("utf-8"));
}

export const BASE = "http://api.test";

export const fresh = {
  network: loadGz("network"),
  validationDetail: loadGz("validation_detail"),
  airport: loadGz("airport_fresh"),
};
export const full = { airport: loadGz("airport_full"), tail: tailFull as Recording };

const RECORDED: Recording[] = [incident, sources, claims, timeline, validation, fresh.network, fresh.validationDetail, fresh.airport];

export function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function respond(r: Recording): Response {
  return json(r.status, r.body);
}

/** Answers from the recordings; `override` replaces a path's answer. */
export function recordedFetcher(override: Record<string, Response | Recording> = {}): Fetcher {
  return async (input) => {
    const path = input.replace(BASE, "");
    const o = override[path];
    if (o) return o instanceof Response ? o : respond(o);
    const hit = RECORDED.find((r) => r.url === path);
    return hit ? respond(hit) : json(404, { detail: `no recording for ${path}` });
  };
}
