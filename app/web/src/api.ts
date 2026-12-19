import { useQuery } from "@tanstack/react-query";

export type FeatureKey =
  | "cost_per_beneficiary"
  | "brand_share"
  | "opioid_share"
  | "opioid_la_share"
  | "day_supply_per_claim"
  | "payments_usd";

export const FEATURE_KEYS: FeatureKey[] = [
  "cost_per_beneficiary",
  "brand_share",
  "opioid_share",
  "opioid_la_share",
  "day_supply_per_claim",
  "payments_usd",
];

export type Unit = "usd" | "share" | "days";

export interface Meta {
  years: number[];
  specialties: string[];
  states: string[];
  features: Record<FeatureKey, { label: string; unit: Unit }>;
  reasons: string[];
}

export interface YearSummary {
  data_year: number;
  prescribers_scored: number;
  prescribers_flagged: number;
  drug_cost: number;
  flagged_drug_cost: number;
  flagged_cost_share: number;
  claims: number;
  payments_usd: number;
  flagged_payments_usd: number;
  specialties: number;
  later_excluded: number;
  later_excluded_flagged: number;
}

export interface Summary {
  year: number;
  summary: YearSummary;
  trend: Pick<YearSummary, "data_year" | "prescribers_scored" | "prescribers_flagged" | "flagged_cost_share" | "drug_cost">[];
  by_reason: { reason: string; prescribers: number }[];
  specialties: { specialty: string; prescribers: number; flagged: number; flagged_rate: number }[];
}

type Z = { [K in FeatureKey as `z_${K}`]: number | null };

export type WorkItem = {
  prescriber_id: string;
  specialty: string;
  state: string;
  peer_level: "state" | "national";
  peer_count: number;
  total_claims: number;
  total_drug_cost: number;
  cost_per_beneficiary: number | null;
  opioid_share: number | null;
  brand_share: number | null;
  payments_usd: number;
  risk_score: number;
  risk_rank: number;
  far_above: number;
  reasons: string | null;
  excluded_after: boolean;
} & Z;

export interface Worklist {
  year: number;
  total: number;
  page: number;
  page_size: number;
  items: WorkItem[];
}

export type PrescriberYear = WorkItem & {
  data_year: number;
  total_beneficiaries: number;
  day_supply_per_claim: number | null;
  opioid_la_share: number | null;
  z_score: number;
  iforest_score: number;
  is_flagged: boolean;
  scored_in_year: number;
};

export interface FeatureEvidence {
  key: FeatureKey;
  label: string;
  unit: Unit;
  value: number | null;
  z: number | null;
  peer_p50: number | null;
  peer_p90: number | null;
  peer_p99: number | null;
  percentile: number | null;
}

export interface Dossier {
  prescriber_id: string;
  year: number;
  current: PrescriberYear;
  history: PrescriberYear[];
  features: FeatureEvidence[];
  reasons: string[];
}

export interface Distribution {
  feature: FeatureKey;
  label: string;
  unit: Unit;
  year: number;
  value: number | null;
  peers: number;
  bins: { x0: number; x1: number; n: number }[];
}

export interface DrugRow {
  data_year: number;
  brand_name: string;
  generic_name: string;
  claims: number;
  drug_cost: number;
  is_opioid: boolean;
  is_opioid_long_acting: boolean;
  is_brand: boolean;
  claim_share: number;
  specialty_claim_share: number | null;
  share_ratio: number | null;
}

export interface ValidationRow {
  data_year: number;
  score: "combined" | "peer_z" | "isolation_forest";
  k: number;
  prescribers: number;
  positives: number;
  base_rate: number;
  hits: number;
  precision_at_k: number;
  lift: number | null;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

async function get<T>(path: string, params: Record<string, string | number | boolean | undefined | null> = {}): Promise<T> {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const url = q.toString() ? `${path}?${q}` : path;
  const r = await fetch(url, { headers: { Accept: "application/json" } });
  if (!r.ok) {
    let detail = r.statusText;
    try {
      const body = await r.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* not json */
    }
    throw new ApiError(r.status, detail);
  }
  return r.json() as Promise<T>;
}

const stale = { staleTime: 5 * 60_000 };

export const useMeta = () => useQuery({ queryKey: ["meta"], queryFn: () => get<Meta>("/api/meta"), ...stale });
export const useSummary = (year?: number) =>
  useQuery({ queryKey: ["summary", year], queryFn: () => get<Summary>("/api/summary", { year }), ...stale });

export interface WorkFilters {
  year?: number;
  specialty?: string;
  state?: string;
  reason?: string;
  flagged_only: boolean;
  sort: "risk" | "cost" | "opioid" | "payments" | "far_above";
  page: number;
}

export const useWorklist = (f: WorkFilters) =>
  useQuery({
    queryKey: ["worklist", f],
    queryFn: () => get<Worklist>("/api/worklist", { ...f, page_size: 25 }),
    placeholderData: (prev) => prev,
    ...stale,
  });

export const useDossier = (id: string, year?: number) =>
  useQuery({ queryKey: ["dossier", id, year], queryFn: () => get<Dossier>(`/api/prescribers/${encodeURIComponent(id)}`, { year }), ...stale, retry: false });

export const useDistribution = (id: string, feature: FeatureKey, year?: number) =>
  useQuery({
    queryKey: ["dist", id, feature, year],
    queryFn: () => get<Distribution>(`/api/prescribers/${encodeURIComponent(id)}/distribution`, { feature, year }),
    ...stale,
  });

export const useDrugs = (id: string, year?: number) =>
  useQuery({
    queryKey: ["drugs", id, year],
    queryFn: () => get<{ year: number | null; items: DrugRow[]; note?: string }>(`/api/prescribers/${encodeURIComponent(id)}/drugs`, { year }),
    ...stale,
  });

export const useValidation = () =>
  useQuery({ queryKey: ["validation"], queryFn: () => get<{ rows: ValidationRow[] }>("/api/validation"), ...stale });

export const useQuality = () =>
  useQuery({
    queryKey: ["quality"],
    queryFn: () => get<{ expectations: { suite: string; expectation: string; kwargs: string; success: boolean; validated_at: string }[] }>("/api/quality"),
    ...stale,
  });

export const searchPrescribers = (q: string) =>
  get<{ prescriber_id: string; latest_year: number; specialty: string; state: string; max_risk_score: number }[]>("/api/search", { q });

export interface StudyBrand {
  brand: string;
  avg_post_att: number | null;
  all_post_above_zero: boolean | null;
  pre_trend_flag: boolean | null;
  n_treated: number;
  points: { event_time: number; att: number; lo: number | null; hi: number | null; n_treated: number }[];
}

export const useStudy = () =>
  useQuery({ queryKey: ["study"], queryFn: () => get<{ brands: StudyBrand[] }>("/api/study"), ...stale });
