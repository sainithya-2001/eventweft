/** Everything the Incident Overview reads, fetched together. Each part can fail on its own without hiding the rest. */
import { apiGet, type ApiResult, type Fetcher, apiBaseUrl } from "@/lib/api";
import type { Claim, Incident, Source, TimelineEvent, ValidationList } from "@/lib/types";
import type { Detail } from "@/lib/validation";

export const INCIDENT_ID = "faa-notam-2023-01-11";

export interface OverviewData {
  incident: ApiResult<Incident>;
  sources: ApiResult<Source[]>;
  claims: ApiResult<Claim[]>;
  timeline: ApiResult<TimelineEvent[]>;
  validation: ApiResult<ValidationList>;
  /** The baseline record's detail (hourly network series), for the hero figure; null when there is no baseline. */
  baselineDetail: ApiResult<Detail> | null;
}

export async function loadOverview(fetcher: Fetcher = fetch, base: string = apiBaseUrl(), incidentId: string = INCIDENT_ID): Promise<OverviewData> {
  const id = encodeURIComponent(incidentId);
  const [incident, sources, claims, timeline, validation] = await Promise.all([
    apiGet<Incident>(`/incidents/${id}`, fetcher, base),
    apiGet<Source[]>(`/incidents/${id}/sources`, fetcher, base),
    apiGet<Claim[]>(`/incidents/${id}/claims`, fetcher, base),
    apiGet<TimelineEvent[]>(`/incidents/${id}/timeline`, fetcher, base),
    apiGet<ValidationList>("/validation", fetcher, base),
  ]);
  const baseline = validation.kind === "ok" ? validation.data.records.find((r) => r.variant === "baseline") : undefined;
  const baselineDetail = baseline
    ? await apiGet<Detail>(`/validation/${encodeURIComponent(baseline.record_id)}?panels=false`, fetcher, base)
    : null;
  return { incident, sources, claims, timeline, validation, baselineDetail };
}
