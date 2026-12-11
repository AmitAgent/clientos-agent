/** Browser-side client for leads (7B, 7C). It calls the Next proxy. */

import { request } from "@/features/organizations/client";

export type LeadStage =
  | "discovered"
  | "researched"
  | "solution_prepared"
  | "contacted"
  | "replied"
  | "interested"
  | "human_intervention"
  | "demo_scheduled"
  | "converted"
  | "rejected"
  | "do_not_contact";

export interface StageInfo {
  stage: LeadStage;
  label: string;
  closed: boolean;
  to: LeadStage[];
  reason_required_to: LeadStage[];
}

export interface Lead {
  id: string;
  organization_id: string;
  organization: {
    id: string;
    name: string;
    city: string | null;
    industry: string | null;
    website: string | null;
  };
  stage: LeadStage;
  stage_label: string;
  stage_reason: string | null;
  stage_changed_at: string;
  owner_id: string | null;
  owner_name: string | null;
  source: string;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface LeadPage {
  items: Lead[];
  total: number;
  limit: number;
  offset: number;
  counts: Record<LeadStage, number>;
}

export interface LeadActivity {
  id: string;
  kind: "created" | "stage_changed" | "owner_changed" | "note" | "merged" | "archived" | "restored";
  from_stage: LeadStage | null;
  to_stage: LeadStage | null;
  reason: string | null;
  actor: string;
  actor_id: string | null;
  actor_name: string | null;
  data: Record<string, unknown>;
  created_at: string;
}

export interface Owner {
  id: string;
  name: string;
  email: string;
}

export interface LeadFilters {
  stages: LeadStage[];
  owner: string; // "" any, "none" unassigned, else a user id
  q: string;
  sort: "stage_changed_at" | "created_at" | "name";
  order: "asc" | "desc";
  limit: number;
  offset: number;
}

const base = "/api/leads";

export function listLeads(filters: LeadFilters) {
  const params = new URLSearchParams();
  for (const stage of filters.stages) params.append("stage", stage);
  if (filters.owner === "none") params.set("unassigned", "true");
  else if (filters.owner) params.set("owner_id", filters.owner);
  if (filters.q.trim()) params.set("q", filters.q.trim());
  params.set("sort", filters.sort);
  params.set("order", filters.order);
  params.set("limit", String(filters.limit));
  params.set("offset", String(filters.offset));
  return request<LeadPage>(`${base}?${params.toString()}`);
}

export const getStages = () => request<StageInfo[]>(`${base}/stages`);
export const getOwners = () => request<Owner[]>(`${base}/owners`);
export const getLead = (id: string) => request<Lead>(`${base}/${id}`);
export const getOrganizationLead = (orgId: string) =>
  request<Lead>(`/api/organizations/${orgId}/lead`);
export const getTimeline = (id: string) => request<LeadActivity[]>(`${base}/${id}/activities`);
export const createLead = (organizationId: string) =>
  request<Lead>(base, { method: "POST", body: { organization_id: organizationId } });
export const moveLead = (id: string, stage: LeadStage, reason?: string) =>
  request<Lead>(`${base}/${id}/stage`, {
    method: "POST",
    body: reason ? { stage, reason } : { stage },
  });
export const setOwner = (id: string, ownerId: string | null) =>
  request<Lead>(`${base}/${id}`, { method: "PATCH", body: { owner_id: ownerId } });
export const addNote = (id: string, text: string) =>
  request<LeadActivity>(`${base}/${id}/notes`, { method: "POST", body: { text } });
