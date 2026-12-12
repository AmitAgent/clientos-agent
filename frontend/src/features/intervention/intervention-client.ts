/** Browser-side client for human intervention (12B-12G). It calls the Next proxy, never FastAPI. */

import { request } from "@/features/organizations/client";

export type Urgency = "low" | "normal" | "high";
export type InterventionStatus = "open" | "acknowledged" | "in_progress" | "resolved" | "dismissed";
export const OUTCOMES = [
  "handled",
  "interested",
  "demo_scheduled",
  "not_interested",
  "converted",
  "no_response",
  "other",
] as const;
export type Outcome = (typeof OUTCOMES)[number];

export interface Intervention {
  id: string;
  organization_id: string;
  organization_name: string | null;
  session_id: string | null;
  lead_id: string | null;
  communication_log_id: string | null;
  reason: string;
  urgency: Urgency;
  status: InterventionStatus;
  title: string;
  detail: string;
  recommended_action: string | null;
  trigger_count: number;
  last_triggered_at: string;
  acknowledged_at: string | null;
  taken_over_at: string | null;
  resolved_at: string | null;
  outcome: Outcome | null;
  resolution_note: string | null;
  created_at: string;
}

export interface PacketFacts {
  organization: {
    id: string;
    name: string;
    industry: string | null;
    city: string | null;
    state: string | null;
    website: string | null;
    phone: string | null;
  };
  contacts: {
    id: string;
    name: string | null;
    role: string | null;
    email: string | null;
    phone: string | null;
    decision_maker: boolean;
  }[];
  lead_stage: string | null;
  trigger: {
    reason: string;
    urgency: Urgency;
    detail: string;
    recommended_action: string | null;
    message: string | null;
    channel: string | null;
    count: number;
  };
  conversation_summary: string | null;
  requirements: string[];
  objections: string[];
  preferences: string[];
  proposal: string | null;
  claims_to_confirm: { id: string; text: string; status: string; source: string | null }[];
  recent_messages: {
    id: string;
    direction: "inbound" | "outbound";
    channel: string;
    at: string;
    body: string;
  }[];
  transcript_link: string | null;
  briefing_error?: string;
}

export interface Packet {
  id: string;
  version: number;
  packet: PacketFacts;
  summary: string | null;
  next_action: string | null;
  built_from_log_id: string | null;
  execution_id: string | null;
  created_at: string;
}

export interface InterventionDetail extends Intervention {
  packet: Packet | null;
  ai_paused: boolean;
  lead_stage: string | null;
}

export interface InterventionCounts {
  active: number;
  open: number;
  high: number;
}

export interface InterventionAction {
  intervention: Intervention;
  lead: Record<string, unknown>;
}

export interface Notification {
  id: string;
  kind: string;
  title: string;
  body: string;
  link: string | null;
  urgency: Urgency;
  organization_id: string | null;
  intervention_id: string | null;
  demo_id: string | null;
  deliver_after: string;
  read_at: string | null;
  email_status: string;
  emailed_at: string | null;
  created_at: string;
}

export interface Preferences {
  email_enabled: boolean;
  email_address: string | null;
  email_min_urgency: Urgency;
  quiet_start_hour: number;
  quiet_end_hour: number;
  timezone: string;
  digest: boolean;
}

export type DemoMode = "online" | "in_person" | "phone";
export type DemoStatus = "scheduled" | "completed" | "cancelled" | "no_show";

export interface Demo {
  id: string;
  organization_id: string;
  organization_name: string | null;
  lead_id: string | null;
  contact_id: string | null;
  intervention_id: string | null;
  scheduled_at: string;
  duration_minutes: number;
  mode: DemoMode;
  location: string | null;
  notes: string | null;
  status: DemoStatus;
  sequence: number;
  reminder_at: string | null;
  created_at: string;
}

export interface DemoPayload {
  scheduled_at: string;
  duration_minutes: number;
  mode: DemoMode;
  location?: string | null;
  notes?: string | null;
  contact_id?: string | null;
  intervention_id?: string | null;
}

const base = "/api/interventions";

export const listInterventions = (status = "active") =>
  request<Intervention[]>(`${base}?status=${encodeURIComponent(status)}`);
export const getInterventionCounts = () => request<InterventionCounts>(`${base}/counts`);
export const getIntervention = (id: string) => request<InterventionDetail>(`${base}/${id}`);
export const rebuildPacket = (id: string) =>
  request<InterventionDetail>(`${base}/${id}/packet`, { method: "POST" });
export const acknowledge = (id: string) =>
  request<InterventionAction>(`${base}/${id}/acknowledge`, { method: "POST" });
export const takeOver = (id: string) =>
  request<InterventionAction>(`${base}/${id}/take-over`, { method: "POST" });
export const resolveIntervention = (
  id: string,
  body: { outcome: Outcome; note?: string; lead_stage?: string; resume_ai?: boolean },
) => request<InterventionAction>(`${base}/${id}/resolve`, { method: "POST", body });
export const dismissIntervention = (id: string, note?: string) =>
  request<InterventionAction>(`${base}/${id}/dismiss`, { method: "POST", body: { note } });

export const listNotifications = (unread = false) =>
  request<{ items: Notification[]; unread: number }>(
    `/api/notifications${unread ? "?unread=true" : ""}`,
  );
export const readNotification = (id: string) =>
  request<Notification>(`/api/notifications/${id}/read`, { method: "POST" });
export const readAllNotifications = () =>
  request<{ read: number }>("/api/notifications/read-all", { method: "POST" });

export const getPreferences = () => request<Preferences>("/api/notification-preferences");
export const savePreferences = (body: Partial<Preferences>) =>
  request<Preferences>("/api/notification-preferences", { method: "PUT", body });

export const listDemos = (organizationId: string) =>
  request<Demo[]>(`/api/demos?organization_id=${encodeURIComponent(organizationId)}`);
export const scheduleDemo = (organizationId: string, body: DemoPayload) =>
  request<{ demo: Demo; lead: Record<string, unknown> }>(
    `/api/organizations/${organizationId}/demos`,
    { method: "POST", body },
  );
export const updateDemo = (id: string, body: Partial<DemoPayload> & { status?: DemoStatus }) =>
  request<Demo>(`/api/demos/${id}`, { method: "PATCH", body });
export const demoIcsUrl = (id: string) => `/api/demos/${id}/ics`;

export const REASON_LABELS: Record<string, string> = {
  interest: "Interested",
  demo_request: "Demo request",
  meeting_request: "In-person meeting",
  pricing: "Pricing",
  custom_development: "Custom development",
  complaint: "Complaint",
  beyond_authority: "Beyond the AI",
  ambiguous_decline: "Possible opt-out",
  no_objection_answer: "Objection",
  unclassified: "Unclassified",
  needs_review: "Needs review",
};
