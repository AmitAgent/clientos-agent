/** Browser-side client for campaigns (8C, 8D) and outreach drafts (8F, 8G). It calls the Next proxy. */

import { request } from "@/features/organizations/client";

export type Channel = "email" | "whatsapp" | "sms" | "voice";
export type CampaignStatus = "draft" | "active" | "paused" | "completed" | "archived";
export type CampaignAction = "activate" | "pause" | "resume" | "complete" | "archive";
export type TargetStatus =
  "pending" | "drafted" | "approved" | "sent" | "replied" | "declined" | "skipped";
export type DraftStatus =
  "draft" | "pending_approval" | "approved" | "rejected" | "queued" | "sent" | "cancelled";

export const TARGET_STATUSES: TargetStatus[] = [
  "pending",
  "drafted",
  "approved",
  "sent",
  "replied",
  "declined",
  "skipped",
];

export interface Campaign {
  id: string;
  name: string;
  description: string | null;
  channel: Channel;
  status: CampaignStatus;
  product_key?: "institute_os" | null;
  language: "en" | "hi";
  daily_cap: number;
  window_start_hour: number;
  window_end_hour: number;
  criteria: Record<string, unknown>;
  voice_script?: { purpose?: string | null; questions?: string[]; language?: "en" | "hi" };
  started_at: string | null;
  paused_at: string | null;
  completed_at: string | null;
  /** Set when the system paused it (deliverability, 9H). */
  pause_reason: string | null;
  complaint_count: number;
  created_at: string;
  updated_at: string;
  counts: Partial<Record<TargetStatus, number>>;
  total_targets: number;
}

export interface CampaignPayload {
  name: string;
  description?: string | null;
  channel: Channel;
  product_key?: "institute_os" | null;
  language: "en" | "hi";
  daily_cap: number;
  window_start_hour: number;
  window_end_hour: number;
}

/** The organization filters (2C) plus lead stages. */
export interface Criteria {
  q?: string;
  state?: string;
  city?: string;
  industry?: string;
  source?: string;
  lead_stages?: string[];
  /** Leaves out organizations known to be smaller; unknown strength stays in. */
  min_students?: number;
}

export interface TargetsPreview {
  matching: number;
  already_in_campaign: number;
  sample: string[];
}

export interface TargetsAdded {
  added: number;
  eligible: number;
  skipped: number;
  already_in_campaign: string[];
  unknown: string[];
}

export interface Target {
  id: string;
  organization_id: string;
  organization_name: string;
  organization_city: string | null;
  contact_id: string | null;
  contact_name: string | null;
  contact_address: string | null;
  status: TargetStatus;
  skip_reason: string | null;
  blocks: { code?: string; message?: string }[];
  checked_at: string | null;
  sent_at: string | null;
  draft_id: string | null;
  draft_status: DraftStatus | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface LintViolation {
  rule: string;
  message: string;
  section: string;
  text: string;
}

export interface Draft {
  id: string;
  organization_id: string;
  organization_name: string;
  contact_id: string | null;
  campaign_id: string | null;
  target_id: string | null;
  channel: Channel;
  language: string;
  kind: string;
  lineage_id: string;
  version: number;
  is_current: boolean;
  status: DraftStatus;
  subject: string | null;
  body: string;
  question: string | null;
  facts: { id: string | null; text: string; kind?: string; excerpt?: string }[];
  lint: {
    passed?: boolean;
    violations?: LintViolation[];
    judge?: unknown;
    [key: string]: unknown;
  };
  edited: boolean;
  approved_by_id: string | null;
  approved_at: string | null;
  rejected_at: string | null;
  rejection_reason: string | null;
  queued_at: string | null;
  sent_at: string | null;
  communication_log_id: string | null;
  whatsapp_template_id?: string | null;
  template_params?: string[];
  /** Conversation replies (11E, 12F). */
  session_id?: string | null;
  reply_to_log_id?: string | null;
  origin?: "ai" | "human";
  created_at: string;
  max_chars: number;
}

export interface BulkResult {
  draft_id: string;
  ok: boolean;
  code: string | null;
  message: string | null;
}

export interface SendDecision {
  id: string;
  draft_id: string | null;
  allowed: boolean;
  rules: { rule: string; ok: boolean; message: string }[];
  reason: string | null;
  created_at: string;
}

/** A message the owner sends by hand (10C: WhatsApp without opt-in). */
export interface AssistedTask {
  id: string;
  status: "open" | "done" | "dismissed";
  title: string;
  reason: string;
  address: string | null;
  body: string;
  link: string | null;
}

export interface QueueResult {
  draft: Draft;
  outcome: "denied" | "queued" | "sent" | "failed" | "task";
  decision: SendDecision;
  task?: AssistedTask | null;
}

export interface CampaignSendResult {
  attempted: number;
  sent: number;
  queued: number;
  denied: number;
  failed: number;
  task?: number;
  results: QueueResult[];
}

export interface Job {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  progress: number;
  result: Record<string, unknown> | null;
  error: string | null;
}

const base = "/api/campaigns";

/** Empty strings and empty lists are not filters. */
export function cleanCriteria(criteria: Criteria): Criteria {
  const out: Criteria = {};
  for (const key of ["q", "state", "city", "industry", "source"] as const) {
    const value = criteria[key]?.trim();
    if (value) out[key] = value;
  }
  if (criteria.lead_stages?.length) out.lead_stages = criteria.lead_stages;
  if (criteria.min_students) out.min_students = criteria.min_students;
  return out;
}

export const listCampaigns = () => request<Campaign[]>(base);
export const getCampaign = (id: string) => request<Campaign>(`${base}/${id}`);
export const createCampaign = (body: CampaignPayload) =>
  request<Campaign>(base, { method: "POST", body });
export const updateCampaign = (id: string, body: Partial<CampaignPayload>) =>
  request<Campaign>(`${base}/${id}`, { method: "PATCH", body });
export const changeStatus = (id: string, action: CampaignAction) =>
  request<Campaign>(`${base}/${id}/status`, { method: "POST", body: { action } });

export const previewTargets = (id: string, criteria: Criteria) =>
  request<TargetsPreview>(`${base}/${id}/targets/preview`, {
    method: "POST",
    body: cleanCriteria(criteria),
  });
export const addTargets = (id: string, criteria: Criteria) =>
  request<TargetsAdded>(`${base}/${id}/targets`, {
    method: "POST",
    body: { criteria: cleanCriteria(criteria) },
  });
export const recheckTargets = (id: string) =>
  request<Record<string, number>>(`${base}/${id}/targets/recheck`, { method: "POST" });
export const removeTarget = (id: string, targetId: string) =>
  request<void>(`${base}/${id}/targets/${targetId}`, { method: "DELETE" });
export function listTargets(id: string, status: TargetStatus | "", limit: number, offset: number) {
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (status) params.set("status", status);
  return request<Page<Target>>(`${base}/${id}/targets?${params.toString()}`);
}

export const generateDrafts = (id: string, targetIds?: string[]) =>
  request<{ job_id: string; targets: number }>(`${base}/${id}/drafts/generate`, {
    method: "POST",
    body: targetIds?.length ? { target_ids: targetIds } : {},
  });
export const sendApproved = (id: string) =>
  request<CampaignSendResult>(`${base}/${id}/send`, { method: "POST" });
export const getJob = (id: string) => request<Job>(`/api/jobs/${id}`);

export const getDraft = (id: string) => request<Draft>(`/api/drafts/${id}`);
export const draftHistory = (id: string) => request<Draft[]>(`/api/drafts/${id}/history`);
export const draftDecisions = (id: string) =>
  request<SendDecision[]>(`/api/drafts/${id}/decisions`);
export const editDraft = (id: string, body: { subject: string | null; body: string }) =>
  request<Draft>(`/api/drafts/${id}`, { method: "PATCH", body });
export const approveDraft = (id: string) =>
  request<Draft>(`/api/drafts/${id}/approve`, { method: "POST" });
export const rejectDraft = (id: string, reason: string) =>
  request<Draft>(`/api/drafts/${id}/reject`, { method: "POST", body: { reason } });
export const approveDrafts = (ids: string[]) =>
  request<BulkResult[]>(`/api/drafts/approve`, { method: "POST", body: { draft_ids: ids } });
export const queueDraft = (id: string) =>
  request<QueueResult>(`/api/drafts/${id}/queue`, { method: "POST" });
export const finishTask = (id: string, action: "done" | "dismiss") =>
  request<AssistedTask>(`/api/tasks/${id}/${action}`, { method: "POST" });
