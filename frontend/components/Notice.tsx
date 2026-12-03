/** What a section shows when its API data is not available. A missing artifact is an instruction, not an error page. */
import type { ReactNode } from "react";

import { regenerateCommand, type ApiResult } from "@/lib/api";

export function ArtifactsMissing({ detail, path }: { detail: string; path: string }) {
  const { message, command } = regenerateCommand(detail);
  return (
    <div className="notice notice-missing" role="status">
      <p className="notice-title">{/^not in the static snapshot/i.test(detail) ? "Not in the static snapshot" : "Not in this checkout"}</p>
      <p>{(message || detail).replace(/([^.])$/, "$1.")}</p>
      {command ? (
        <p>
          Regenerate with <code className="command">{command}</code>
        </p>
      ) : null}
      <p className="notice-meta">
        Requested <code>{path}</code>
      </p>
    </div>
  );
}

export function ApiError({ detail, path, status }: { detail: string; path: string; status: number | null }) {
  return (
    <div className="notice notice-error" role="alert">
      <p className="notice-title">{status === null ? "API not reachable" : `API error ${status}`}</p>
      <p>{detail}</p>
      <p className="notice-meta">
        Requested <code>{path}</code>
      </p>
    </div>
  );
}

/** Renders `ok(data)` for a successful result, or the right notice. */
export function Result<T>({ result, ok }: { result: ApiResult<T>; ok: (data: T) => ReactNode }) {
  if (result.kind === "ok") return <>{ok(result.data)}</>;
  if (result.kind === "missing") return <ArtifactsMissing detail={result.detail} path={result.path} />;
  return <ApiError detail={result.detail} path={result.path} status={result.status} />;
}
