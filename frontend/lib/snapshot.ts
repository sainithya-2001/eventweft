/**
 * The static snapshot data mode (deploy/vercel). With EVENTWEFT_DATA_MODE=snapshot every page reads the API responses
 * stored in public/snapshot/ by scripts/export_static_snapshot.py instead of calling the API.
 *
 * Server only: it reads files with node:fs. Pages and the layout import it; components and the lib/* loaders do not,
 * so nothing here reaches the browser bundle. The loaders take a Fetcher, and `pageFetcher()` hands them either the
 * global fetch (API mode) or a fetcher that answers from the snapshot (snapshot mode).
 *
 * URL to file, the same rule as the exporter: the path without its leading slash, then `~` and the query string if
 * there is one, then `.json.gz`. A URL with no file answers 404 with `snapshot_missing`, which the views show as
 * "not in the static snapshot".
 */
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { gunzipSync } from "node:zlib";

import { LIVE_RERUN_LINE, SNAPSHOT_MISSING, type Fetcher } from "@/lib/api";

export { LIVE_RERUN_LINE, SNAPSHOT_MISSING };

export type DataMode = "api" | "snapshot";


export function dataMode(env: Record<string, string | undefined> = process.env): DataMode {
  return env.EVENTWEFT_DATA_MODE === "snapshot" ? "snapshot" : "api";
}

/** public/snapshot under the app's working directory (on Vercel the files are traced into each function). */
export function snapshotDir(env: Record<string, string | undefined> = process.env): string {
  return env.EVENTWEFT_SNAPSHOT_DIR || join(process.cwd(), "public", "snapshot");
}

/** The snapshot file of an API path, or null for anything that is not a plain API path. */
export function snapshotFile(pathAndQuery: string): string | null {
  const [path, query] = pathAndQuery.split("?", 2) as [string, string | undefined];
  if (!path.startsWith("/") || path.includes("..") || path.includes("\\")) return null;
  return `${path.slice(1)}${query ? `~${query}` : ""}.json.gz`;
}

export interface SnapshotManifest {
  snapshot: string;
  incident_id: string;
  frozen_config_sha256: string;
  total_bytes: number;
  counts: Record<string, number>;
  files: Record<string, { url: string; sha256: string; bytes: number }>;
}

export function readManifest(dir: string = snapshotDir()): SnapshotManifest {
  return JSON.parse(readFileSync(join(dir, "manifest.json"), "utf-8")) as SnapshotManifest;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** Answers API requests from the snapshot files. Only GET is answered: the snapshot cannot run anything. */
export function snapshotFetcher(dir: string = snapshotDir()): Fetcher {
  return async (input, init) => {
    const url = new URL(input, "http://snapshot.invalid");
    const path = `${url.pathname}${url.search}`;
    const method = (init?.method ?? "GET").toUpperCase();
    const file = snapshotFile(path);
    if (method !== "GET" || !file) {
      return json(404, { detail: `${SNAPSHOT_MISSING}: ${method} ${path}. ${LIVE_RERUN_LINE}`, snapshot_missing: true });
    }
    let content: Buffer;
    try {
      content = readFileSync(join(dir, file));
    } catch {
      return json(404, { detail: `${SNAPSHOT_MISSING}: ${path}. ${LIVE_RERUN_LINE}`, snapshot_missing: true });
    }
    return new Response(gunzipSync(content), { status: 200, headers: { "Content-Type": "application/json" } });
  };
}

/** The Fetcher a page passes to its loader. */
export function pageFetcher(env: Record<string, string | undefined> = process.env): Fetcher {
  return dataMode(env) === "snapshot" ? snapshotFetcher(snapshotDir(env)) : fetch;
}

/** The footer text: the API base URL in API mode, the snapshot's frozen config hash in snapshot mode. */
export function sourceText(apiUrl: string, env: Record<string, string | undefined> = process.env): { label: string; value: string } {
  if (dataMode(env) === "api") return { label: "API", value: apiUrl };
  const hash = readManifest(snapshotDir(env)).frozen_config_sha256;
  return { label: "static snapshot", value: `config ${hash.slice(0, 8)}…` };
}
