/**
 * A fetcher that answers from the recorded API responses in test/fixtures/api (see scripts/record_frontend_fixtures.py).
 * The default answers are the fresh-clone recordings (committed files only). `full` holds the recordings made with the
 * run artifacts present, for overriding single paths.
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";

import type { Fetcher } from "@/lib/api";

export interface Recording {
  url: string;
  status: number;
  body: unknown;
}

const DIR = join(__dirname, "fixtures", "api");

export function loadGz<T = unknown>(name: string): Recording & { body: T } {
  return JSON.parse(gunzipSync(readFileSync(join(DIR, `${name}.json.gz`))).toString("utf-8"));
}

export function load<T = unknown>(name: string): Recording & { body: T } {
  return JSON.parse(readFileSync(join(DIR, `${name}.json`), "utf-8"));
}

export const BASE = "http://api.test";

export const fresh = {
  incident: load("incident"),
  sources: load("sources"),
  claims: load("claims"),
  timeline: load("timeline"),
  validation: load("validation"),
  network: loadGz("network"),
  validationDetail: loadGz("validation_detail"),
  validationDetailS2: loadGz("validation_detail_s2"),
  airport: loadGz("airport_fresh"),
  scenarios: load("scenarios"),
  limitations: load("limitations"),
  panelsMissing: load("panels_missing"),
  statesMissing: load("states_missing"),
  runs: JSON.parse(readFileSync(join(DIR, "runs_fresh.json"), "utf-8")) as Recording[],
};

export const full = {
  airport: loadGz("airport_full"),
  tail: load("tail_full"),
  panels: loadGz("panels_full"),
  statesOutage: load("states_outage"),
  statesNoOutage: load("states_no_outage"),
  runOutage: load("run_full_outage"),
  runNoOutage: load("run_full_no_outage"),
  verify: load("verify_full"),
};

const RECORDED: Recording[] = [
  fresh.incident, fresh.sources, fresh.claims, fresh.timeline, fresh.validation, fresh.network, fresh.validationDetail,
  fresh.validationDetailS2, fresh.airport, fresh.scenarios, fresh.limitations, fresh.panelsMissing, ...fresh.runs,
]; // fmt: skip

export function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export function respond(r: Recording): Response {
  return json(r.status, r.body);
}

/**
 * Answers from the recordings; `override` replaces a path's answer. Paths without their own recording that only
 * differ by an airport or run id from a recorded "missing" answer get that answer (a fresh clone has no run artifacts).
 */
export function recordedFetcher(override: Record<string, Response | Recording> = {}): Fetcher {
  return async (input) => {
    const path = input.replace(BASE, "");
    const o = override[path];
    if (o) return o instanceof Response ? o : respond(o);
    const hit = RECORDED.find((r) => r.url === path);
    if (hit) return respond(hit);
    if (/^\/runs\/[^/]+\/states/.test(path)) return respond(fresh.statesMissing);
    if (/^\/validation\/[^/]+\/panels/.test(path)) return respond(fresh.panelsMissing);
    return json(404, { detail: `no recording for ${path}` });
  };
}
