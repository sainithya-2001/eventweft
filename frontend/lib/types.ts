/** The parts of the API responses (design 9) that the views read. */

export interface LabelledValue {
  value: number | null;
  label: string;
  unit?: string;
}

export interface CandidateBoundary {
  wording: string;
  precision: string;
  model_reading_utc: string;
  note: string;
}

export interface Incident {
  id: string;
  title: string;
  date: string;
  domain: string;
  config_state: string;
  summary_window_utc: { start: string; end: string } | null;
  ground_stop: {
    selected: { start_utc: string | null; end_utc: string | null; classification: string; rationale: string };
    candidates: { label: string; source_id: string; start: CandidateBoundary | null; end: CandidateBoundary | null }[];
    claim_ids: string[];
  };
}

export interface Source {
  id: string;
  title: string;
  publisher: string;
  url: string;
  source_type: string;
  published_on: string | null;
  retrieved_on: string | null;
}

export interface ClaimSource {
  source_id: string;
  title: string;
  publisher: string;
  url: string;
  source_type: string;
  locator: string;
  excerpt: string | null;
  dataset_ref: string | null;
}

export interface Claim {
  id: string;
  text: string;
  classification: string;
  confidence: string;
  status: string;
  valid_time: string | null;
  entity_ids?: string[];
  uncertainty_note?: string | null;
  rationale?: string | null;
  sources?: ClaimSource[];
}

export interface TimelineEvent {
  id: string;
  time_utc: string;
  original_time_text: string;
  original_tz: string;
  entity_ids: string[];
  claim_id: string;
  title?: string | null;
}

export const METRICS = [
  "total_excess_departure_delay_minutes",
  "excess_departure_delay_minutes_per_scheduled_departure",
] as const;
export type MetricKey = (typeof METRICS)[number];

export const METRIC_NAMES: Record<MetricKey, string> = {
  total_excess_departure_delay_minutes: "total excess departure delay minutes",
  excess_departure_delay_minutes_per_scheduled_departure: "excess departure delay minutes per scheduled departure",
};

export const HEADLINE_FIELDS = ["observed", "control_mean", "D", "M", "E", "R", "percentage_error"] as const;
export type HeadlineField = (typeof HEADLINE_FIELDS)[number];
export type Headline = Record<MetricKey, Record<HeadlineField, LabelledValue>>;

export type HourKey = "D_raw" | "D_per_departure" | "M_raw" | "M_per_departure";

export interface PositionSummary {
  headline: Headline;
  peak_hour_utc: Record<HourKey, string>;
  recovery_hour_utc: Record<HourKey, string>;
}

export interface ValidationSummary {
  record_id: string;
  variant: string;
  description: string | null;
  origin: string;
  detail: string;
  outage_run_id: string;
  no_outage_run_id: string;
  results_sha256: string;
  ground_stop: { windows: { start_utc: string; end_utc: string; airports: LabelledValue }[] } | null;
  rate_table: string | null;
  positions: { included: PositionSummary; excluded: PositionSummary };
  url: string;
}

export interface ValidationList {
  ordering: string;
  metric_names: string[];
  records: ValidationSummary[];
}
