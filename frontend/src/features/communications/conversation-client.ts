/** Browser-side client for conversations (11A-11G). It calls the Next proxy, never FastAPI. */

import type { Draft, QueueResult } from "@/features/campaigns/campaign-client";
import { request } from "@/features/organizations/client";

export const LABELS = [
  "interested",
  "not_interested",
  "question",
  "pricing_request",
  "demo_request",
  "custom_dev_request",
  "complaint",
  "opt_out",
  "out_of_office",
  "wrong_contact",
  "auto_reply",
  "other",
] as const;
export type Label = (typeof LABELS)[number];

export interface Classification {
  id: string;
  communication_log_id: string;
  label: Label;
  raw_label: string;
  confidence: number;
  evidence: string | null;
  objection: string | null;
  language: string | null;
  source: "rule" | "model" | "none";
  reason: string | null;
  needs_review: boolean;
  corrected_label: Label | null;
  corrected_at: string | null;
  actions: Record<string, unknown>[];
  qualification: Record<string, unknown>;
  created_at: string;
}

export interface Message {
  id: string;
  channel: string;
  direction: "inbound" | "outbound";
  status: string;
  subject: string | null;
  body: string;
  error: string | null;
  address: string | null;
  draft_id: string | null;
  occurred_at: string;
  data: Record<string, unknown>;
  classification: Classification | null;
}

export interface ConversationSummary {
  id: string;
  organization_id: string;
  organization_name: string;
  contact_id: string | null;
  contact_name: string | null;
  lead_id: string | null;
  lead_stage: string | null;
  status: "open" | "closed";
  ai_paused: boolean;
  ai_paused_reason: string | null;
  needs_attention: boolean;
  attention_reason: string | null;
  last_message_at: string | null;
  last_inbound_at: string | null;
  last_message: {
    direction: string;
    channel: string;
    status: string;
    preview: string;
    occurred_at: string;
  } | null;
  last_label: Label | null;
  channels: string[];
  pending_drafts: number;
  created_at: string;
}

export interface MemoryItem {
  text: string;
  log_ids: string[];
  type?: string;
}

export interface ConversationDetail extends ConversationSummary {
  summary: string | null;
  memory: {
    requirements?: MemoryItem[];
    objections?: MemoryItem[];
    preferences?: MemoryItem[];
    objection_replies?: number;
  };
  summarized_messages: number;
  contact_email: string | null;
  contact_phone: string | null;
  messages: Message[];
  drafts: Draft[];
}

export interface ConversationFilters {
  channel?: string;
  attention?: boolean;
  paused?: boolean;
  has_drafts?: boolean;
  organization_id?: string;
  q?: string;
  limit?: number;
  offset?: number;
}

export function listConversations(filters: ConversationFilters) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== "" && value !== false) params.set(key, String(value));
  }
  return request<{ items: ConversationSummary[]; total: number }>(
    `/api/conversations?${params.toString()}`,
  );
}

export const getConversation = (id: string) =>
  request<ConversationDetail>(`/api/conversations/${id}`);

export const setPaused = (id: string, paused: boolean, reason?: string) =>
  request<ConversationDetail>(`/api/conversations/${id}`, {
    method: "PATCH",
    body: { ai_paused: paused, reason: reason || null },
  });

export const clearAttention = (id: string) =>
  request<ConversationDetail>(`/api/conversations/${id}/attention/clear`, { method: "POST" });

export const sendReply = (id: string, body: string, subject?: string) =>
  request<QueueResult | null>(`/api/conversations/${id}/reply`, {
    method: "POST",
    body: { body, subject: subject || null },
  });

export const correctLabel = (id: string, label: Label) =>
  request<Classification>(`/api/classifications/${id}`, { method: "PATCH", body: { label } });

export const simulateInbound = (contactId: string, channel: string, body: string) =>
  request<{ communication_log_id: string; session_id: string | null }>(
    "/api/communications/simulate",
    { method: "POST", body: { contact_id: contactId, channel, body } },
  );

export const labelText = (value: string) => {
  const text = value.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};
