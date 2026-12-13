/** Browser-side client for voice calls (16B-16F). It calls the Next proxy, never FastAPI. */

import { request } from "@/features/organizations/client";

export interface Rule {
  rule: string;
  ok: boolean;
  message: string;
}

export interface Call {
  id: string;
  organization_id: string;
  contact_id: string | null;
  campaign_id: string | null;
  direction: string;
  purpose: "promotional" | "service";
  to_number: string | null;
  status: string;
  outcome: string | null;
  decision: { allowed?: boolean; reason?: string; rules?: Rule[] };
  callback_at: string | null;
  duration_seconds: number | null;
  started_at: string | null;
  ended_at: string | null;
  error: string | null;
  created_at: string;
  organization_name: string | null;
  contact_name: string | null;
}

export interface Turn {
  speaker: "agent" | "person" | string;
  text: string;
}

export interface CallDetail extends Call {
  turns: Turn[];
  recording_url: string | null;
  recording_expires_at: string | null;
  communication_log_id: string | null;
  state: Record<string, unknown>;
}

export interface CallScript {
  purpose?: string | null;
  questions?: string[];
  language?: "en" | "hi";
}

export interface SimulateResult {
  turns: Turn[];
  tools: { tool: string; reason: string }[];
  outcome: string | null;
}

export const STATUSES = [
  "blocked",
  "queued",
  "ringing",
  "in_progress",
  "completed",
  "no_answer",
  "busy",
  "failed",
  "cancelled",
] as const;

export const OUTCOME_TEXT: Record<string, string> = {
  interested: "Interested",
  not_interested: "Not interested",
  callback: "Call back later",
  stop: "Asked not to be called",
  transferred: "Transferred to you",
  human_requested: "Asked for a person",
  no_permission: "Not a good time",
  no_conversation: "No conversation",
};

export const listCalls = (filters: { status?: string; limit?: number; offset?: number }) => {
  const params = new URLSearchParams();
  if (filters.status) params.set("status", filters.status);
  params.set("limit", String(filters.limit ?? 50));
  params.set("offset", String(filters.offset ?? 0));
  return request<{ items: Call[]; total: number }>(`/api/calls?${params}`);
};

export const getCall = (id: string) => request<CallDetail>(`/api/calls/${id}`);

export const cancelCall = (id: string) =>
  request<CallDetail>(`/api/calls/${id}/cancel`, { method: "POST" });

export const requestCall = (
  orgId: string,
  body: { contact_id: string; purpose?: "promotional" | "service"; script?: CallScript },
) => request<CallDetail>(`/api/organizations/${orgId}/calls`, { method: "POST", body });

export const recordDnd = (orgId: string, contactId: string, status: "clear" | "registered") =>
  request<{ dnd_status: string }>(`/api/organizations/${orgId}/contacts/${contactId}/dnd`, {
    method: "PUT",
    body: { status },
  });

export const simulateCall = (body: {
  organization_id: string;
  script?: CallScript;
  lines: string[];
}) => request<SimulateResult>(`/api/calls/simulate`, { method: "POST", body });
