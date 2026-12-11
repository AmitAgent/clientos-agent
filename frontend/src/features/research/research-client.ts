/** Browser-side client for organization research (4D-4G). It calls the Next proxy, never FastAPI. */

import { request } from "@/features/organizations/client";

export type ClaimStatus =
  "sourced" | "inferred" | "assumption" | "unverified" | "confirmed" | "rejected";

export interface ClaimFlag {
  code: string;
  message: string;
  related: string[];
}

export interface Claim {
  id: string;
  claim_text: string;
  category: string;
  status: ClaimStatus;
  machine_status: Exclude<ClaimStatus, "confirmed" | "rejected">;
  confidence: number | null;
  source_url: string | null;
  source_excerpt: string | null;
  research_id: string | null;
  reviewed_at: string | null;
  edited: boolean;
  flags: ClaimFlag[];
  created_at: string;
}

export type RunStatus = "queued" | "running" | "succeeded" | "failed";

export interface ResearchRun {
  id: string;
  status: RunStatus;
  progress: number;
  status_message: string;
  error: string | null;
  start_url: string | null;
  domain: string | null;
  domain_source: "website" | "search" | null;
  page_cap: number;
  pages_fetched: number;
  pages_failed: number;
  search_calls: number;
  llm_calls: number;
  total_cost_usd: number;
  cost_known: boolean;
  claims_count: number;
  claims_merged: number;
  claims_demoted: number;
  claims_kept_reviewed: number;
  stop_reason: "page_cap" | "no_more_pages" | "budget" | null;
  warnings: string[];
  created_at: string;
  finished_at: string | null;
}

export interface ResearchPage {
  url: string;
  source: string;
  status: "pending" | "read" | "failed" | "skipped";
  error: string | null;
  title: string | null;
  claims: number;
  demoted: number;
  from_cache: boolean;
}

export interface ResearchRunDetail extends ResearchRun {
  pages: ResearchPage[];
}

export interface Profile {
  latest_research_id: string | null;
  last_researched_at: string | null;
  industry: string | null;
  industry_label: string | null;
  sub_industry_label: string | null;
  industry_confidence: number | null;
  industry_evidence: string[];
  size_min: number | null;
  size_max: number | null;
  size_unit: string | null;
  size_basis: "sourced" | "assumed" | null;
  size_confidence: number | null;
  digital_maturity: "low" | "medium" | "high" | "unknown" | null;
  digital_signals: { signal: string; direction: "digital" | "manual"; evidence: string[] }[];
  summary_known: { statement: string; evidence: string[] }[];
  summary_assumed: { statement: string; reason: string }[];
  classification_note: string | null;
  confidence: number | null;
  issues: { code: string; message: string }[];
  stale: boolean;
}

export interface ResearchOverview {
  profile: Profile | null;
  latest_run: ResearchRun | null;
  active_run: ResearchRun | null;
  claims_total: number;
  needs_confirmation_count: number;
  stale_after_days: number;
}

export interface ClaimReview {
  status?: "confirmed" | "rejected" | "reopen";
  claim_text?: string;
}

export const isActive = (run: ResearchRun | null | undefined) =>
  run?.status === "queued" || run?.status === "running";

const base = (orgId: string) => `/api/organizations/${orgId}/research`;

export const getResearch = (orgId: string) => request<ResearchOverview>(base(orgId));
export const startResearch = (orgId: string) =>
  request<ResearchRun>(base(orgId), { method: "POST" });
export const listResearchClaims = (orgId: string) =>
  request<{ items: Claim[]; total: number }>(`${base(orgId)}/claims`);
export const listResearchRuns = (orgId: string) => request<ResearchRun[]>(`${base(orgId)}/runs`);
export const getResearchRun = (orgId: string, runId: string) =>
  request<ResearchRunDetail>(`${base(orgId)}/runs/${runId}`);
export const reviewClaim = (orgId: string, claimId: string, body: ClaimReview) =>
  request<Claim>(`${base(orgId)}/claims/${claimId}`, { method: "PATCH", body });
export const listNeedsConfirmation = (orgId: string) =>
  request<{ items: { claim: Claim; reasons: string[] }[]; total: number }>(
    `${base(orgId)}/needs-confirmation`,
  );
