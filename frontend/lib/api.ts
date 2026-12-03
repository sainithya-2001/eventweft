/**
 * Server-side access to the EVENTWEFT API. Pages fetch on the server, so the browser never calls the API directly.
 *
 * Base URL: EVENTWEFT_API_URL (server only; docker-compose sets it to the api service), else NEXT_PUBLIC_API_URL,
 * else http://localhost:8000.
 *
 * A 404 with `artifacts_missing` is not an error: the API is saying that a regenerable artifact is not in this checkout,
 * and its detail names the command that regenerates it. Views show that instruction in place of the missing part.
 */

export const DEFAULT_API_URL = "http://localhost:8000";

/** Snapshot mode (lib/snapshot.ts): the start of a "not in the snapshot" detail, and the line shown in place of a re-run. */
export const SNAPSHOT_MISSING = "not in the static snapshot";
export const LIVE_RERUN_LINE = "Live re-run requires the API — see the README to run locally.";

export type ApiResult<T> =
  | { kind: "ok"; data: T }
  | { kind: "missing"; path: string; detail: string }
  | { kind: "error"; path: string; status: number | null; detail: string };

export type Fetcher = (input: string, init?: RequestInit) => Promise<Response>;

export function apiBaseUrl(env: Record<string, string | undefined> = process.env): string {
  const raw = env.EVENTWEFT_API_URL || env.NEXT_PUBLIC_API_URL || DEFAULT_API_URL;
  return raw.replace(/\/+$/, "");
}

function detailOf(body: unknown): string | null {
  if (body && typeof body === "object" && "detail" in body) {
    const detail = (body as { detail: unknown }).detail;
    return typeof detail === "string" ? detail : JSON.stringify(detail);
  }
  return null;
}

export async function apiGet<T>(path: string, fetcher: Fetcher = fetch, base: string = apiBaseUrl()): Promise<ApiResult<T>> {
  return apiRequest<T>("GET", path, fetcher, base);
}

export async function apiPost<T>(path: string, fetcher: Fetcher = fetch, base: string = apiBaseUrl()): Promise<ApiResult<T>> {
  return apiRequest<T>("POST", path, fetcher, base);
}

async function apiRequest<T>(method: "GET" | "POST", path: string, fetcher: Fetcher, base: string): Promise<ApiResult<T>> {
  let response: Response;
  try {
    response = await fetcher(`${base}${path}`, { method, cache: "no-store", headers: { Accept: "application/json" } });
  } catch {
    return { kind: "error", path, status: null, detail: `The API is not reachable at ${base}.` };
  }
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  if (response.ok) return { kind: "ok", data: body as T };
  const detail = detailOf(body) ?? `HTTP ${response.status}`;
  const flags = body && typeof body === "object" ? (body as { artifacts_missing?: unknown; snapshot_missing?: unknown }) : {};
  if (response.status === 404 && (flags.artifacts_missing === true || flags.snapshot_missing === true)) {
    return { kind: "missing", path, detail };
  }
  return { kind: "error", path, status: response.status, detail };
}

/** Splits "… regenerate with python -m x" into the message and the command, so the command can be shown as code. */
export function regenerateCommand(detail: string): { message: string; command: string | null } {
  const m = /^(.*?);?\s*regenerate with\s+(.+)$/i.exec(detail);
  if (!m) return { message: detail, command: null };
  return { message: (m[1] ?? "").trim(), command: (m[2] ?? "").trim() };
}
