/** Browser-side client for discovery runs (2J). It calls the Next proxy, never FastAPI. */

import { request } from "@/features/organizations/client";

export interface SearchArea {
  latitude: number;
  longitude: number;
  radius_km: number;
}

export interface DiscoveryCriteria {
  industry: string;
  location: string;
  target_type: string | null;
  keywords: string[];
  /** Runs from before the area search have no value. */
  area?: SearchArea | null;
  quantity: number;
}

export type RunStatus = "queued" | "running" | "succeeded" | "failed";

export interface DiscoveryRun {
  id: string;
  provider: string;
  criteria: DiscoveryCriteria;
  status: RunStatus;
  progress: number;
  results_count: number;
  created_count: number;
  duplicate_count: number;
  invalid_count: number;
  calls_made: number;
  estimated_cost_usd: number;
  truncated: boolean;
  stop_reason: "quantity_reached" | "no_more_results" | "cost_cap" | null;
  status_message: string;
  error: string | null;
  created_at: string;
  finished_at: string | null;
}

export interface DiscoveryOutcome {
  name: string;
  source_ref: string;
  city: string | null;
  website: string | null;
  status: "created" | "duplicate" | "invalid";
  organization_id: string | null;
  duplicate_of_id: string | null;
  duplicate_of_name: string | null;
  reason: string | null;
}

export interface DiscoveryRunDetail extends DiscoveryRun {
  results: DiscoveryOutcome[];
}

export const isActive = (run: DiscoveryRun) => run.status === "queued" || run.status === "running";

export const startDiscovery = (criteria: DiscoveryCriteria) =>
  request<DiscoveryRun>("/api/discovery/runs", { method: "POST", body: criteria });
export const listDiscoveryRuns = () => request<DiscoveryRun[]>("/api/discovery/runs?limit=10");
export const getDiscoveryRun = (id: string) =>
  request<DiscoveryRunDetail>(`/api/discovery/runs/${id}`);
