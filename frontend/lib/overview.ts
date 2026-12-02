/** Everything the Incident Overview reads, fetched together. Each part can fail on its own without hiding the rest. */
import { apiGet, type ApiResult, type Fetcher, apiBaseUrl } from "@/lib/api";
import type { Claim, Incident, Source, TimelineEvent, ValidationList } from "@/lib/types";

export const INCIDENT_ID = "faa-notam-2023-01-11";

export interface OverviewData {
  incident: ApiResult<Incident>;
  sources: ApiResult<Source[]>;
  claims: ApiResult<Claim[]>;
  timeline: ApiResult<TimelineEvent[]>;
  validation: ApiResult<ValidationList>;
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
  return { incident, sources, claims, timeline, validation };
}
