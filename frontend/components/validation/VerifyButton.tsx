"use client";

/** "Re-run and verify": asks the API to re-run a stored run from its record and compare the bytes with the stored result. */
import { useState } from "react";

import { ArtifactsMissing, ApiError } from "@/components/Notice";
import type { ApiResult } from "@/lib/api";
import type { VerifyResult } from "@/lib/validation";

type State = { kind: "idle" } | { kind: "running" } | { kind: "done"; result: ApiResult<VerifyResult> };

export function VerifyButton({ runId, verify }: { runId: string; verify: (runId: string) => Promise<ApiResult<VerifyResult>> }) {
  const [state, setState] = useState<State>({ kind: "idle" });
  const run = async () => {
    setState({ kind: "running" });
    setState({ kind: "done", result: await verify(runId) });
  };
  return (
    <div className="verify" data-verify={runId}>
      <button type="button" onClick={run} disabled={state.kind === "running"} aria-describedby={`verify-${runId}`}>
        {state.kind === "running" ? "Re-running…" : "Re-run and verify"}
      </button>
      <div id={`verify-${runId}`} aria-live="polite">
        {state.kind === "done" && state.result.kind === "ok" ? (
          <p className={state.result.data.byte_identical ? "verify-yes" : "verify-no"} data-byte-identical={String(state.result.data.byte_identical)}>
            {state.result.data.byte_identical ? "Byte-identical" : "Not byte-identical"}: stored <code>{state.result.data.stored_result_sha256.slice(0, 12)}…</code>, re-run{" "}
            <code>{state.result.data.rerun_result_sha256 ? `${state.result.data.rerun_result_sha256.slice(0, 12)}…` : "none"}</code>
            {state.result.data.matches_frozen_record === null ? null : state.result.data.matches_frozen_record ? "; matches the frozen record" : "; differs from the frozen record"}
            {state.result.data.problem ? <span className="block small">{state.result.data.problem}</span> : null}
          </p>
        ) : null}
        {state.kind === "done" && state.result.kind === "missing" ? <ArtifactsMissing detail={state.result.detail} path={state.result.path} /> : null}
        {state.kind === "done" && state.result.kind === "error" ? <ApiError detail={state.result.detail} path={state.result.path} status={state.result.status} /> : null}
      </div>
    </div>
  );
}
