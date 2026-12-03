/**
 * Snapshot mode's stand-in for "Re-run and verify": the stored result hash, the frozen record's hash and whether they
 * match, from the verify answer the exporter stored for this run. Nothing is re-run in the browser or on the server.
 */
import { ArtifactsMissing, ApiError } from "@/components/Notice";
import { LIVE_RERUN_LINE, type ApiResult } from "@/lib/api";
import type { VerifyResult } from "@/lib/validation";

const short = (sha: string | null) => (sha ? `${sha.slice(0, 12)}…` : "none");

export function StoredVerification({ runId, result }: { runId: string; result: ApiResult<VerifyResult> | null }) {
  return (
    <div className="verify verify-stored" data-stored-verify={runId}>
      {result?.kind === "ok" ? (
        <p data-matches-frozen-record={String(result.data.matches_frozen_record)}>
          Stored result <code title={result.data.stored_result_sha256}>{short(result.data.stored_result_sha256)}</code>, frozen record{" "}
          <code title={result.data.recorded_result_sha256 ?? undefined}>{short(result.data.recorded_result_sha256)}</code>
          {result.data.matches_frozen_record === null ? null : result.data.matches_frozen_record ? ": matches the frozen record" : ": differs from the frozen record"}
          {result.data.byte_identical ? <span className="block small">Re-run byte-identical when this snapshot was exported.</span> : null}
        </p>
      ) : null}
      {result?.kind === "missing" ? <ArtifactsMissing detail={result.detail} path={result.path} /> : null}
      {result?.kind === "error" ? <ApiError detail={result.detail} path={result.path} status={result.status} /> : null}
      <p className="muted small" data-live-rerun-line="">{LIVE_RERUN_LINE}</p>
    </div>
  );
}
