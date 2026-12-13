/** Browser-side client for clients, projects, billing and support (18A-18G). */

import { request } from "@/features/organizations/client";

export interface Client {
  id: string;
  organization_id: string;
  lead_id: string | null;
  name: string;
  status: "active" | "paused" | "former" | "reverted";
  converted_at: string;
  converted_from_stage: string | null;
  proposal_id: string | null;
  notes: string;
  reverted_at: string | null;
  revert_reason: string | null;
}

export interface ClientDetail extends Client {
  contacts: {
    contact_id: string;
    name: string | null;
    role: string;
    email: string | null;
    phone: string | null;
    is_primary: boolean;
  }[];
  projects: number;
  open_tickets: number;
  upcoming_renewals: number;
}

export interface TimelineItem {
  kind: string;
  at: string;
  title: string;
  ref_type: string;
  ref_id: string;
  channel?: string | null;
  direction?: string | null;
}

export interface Feedback {
  id: string;
  kind: "client" | "internal";
  body: string;
  rating: number | null;
  author_name: string | null;
  author_role: string | null;
  source: string;
  verified: boolean;
  publish_permitted: boolean;
  publish_scope: string | null;
  permission_date: string | null;
  permission_by: string | null;
  permission_withdrawn_at: string | null;
  created_at: string;
}

export interface Requirement {
  id: string;
  position: number;
  title: string;
  detail: string;
  source: string;
  status: "todo" | "in_progress" | "delivered" | "dropped";
  estimate_days: number | null;
  actual_days: number | null;
  delivered_at: string | null;
}

export interface Milestone {
  id: string;
  title: string;
  goal: string;
  status: "planned" | "in_progress" | "done" | "slipped";
  due_date: string | null;
  completed_at: string | null;
}

export interface Project {
  id: string;
  client_id: string;
  organization_id: string;
  proposal_id: string | null;
  name: string;
  summary: string;
  status: string;
  estimate_days: number | null;
  actual_days: number | null;
  start_date: string | null;
  target_date: string | null;
  delivered_at: string | null;
  created_at: string;
}

export interface ProjectDetail extends Project {
  requirements: Requirement[];
  milestones: Milestone[];
  delivered: Requirement[];
}

export interface Invoice {
  id: string;
  client_id: string;
  number: string;
  description: string;
  currency: string;
  amount: string;
  status: string;
  issued_on: string | null;
  due_on: string | null;
  paid_on: string | null;
  paid: string;
  overdue: boolean;
  client_name: string | null;
}

export interface Ticket {
  id: string;
  client_id: string;
  title: string;
  body: string;
  priority: "low" | "normal" | "high";
  status: "open" | "in_progress" | "waiting" | "resolved" | "closed";
  resolution: string | null;
  opened_at: string;
  resolved_at: string | null;
  client_name: string | null;
}

export interface Renewal {
  id: string;
  client_id: string;
  kind: string;
  description: string;
  renews_on: string;
  cancelled_at: string | null;
  client_name: string | null;
}

export interface Summary {
  summary: string;
  citations: { item_id: string; kind: string; when: string; text: string }[];
  suggestions: { title: string; rationale: string; basis: string }[];
}

export const TICKET_MOVES: Record<Ticket["status"], Ticket["status"][]> = {
  open: ["in_progress", "waiting", "resolved", "closed"],
  in_progress: ["waiting", "resolved", "open"],
  waiting: ["in_progress", "resolved", "open"],
  resolved: ["closed", "open"],
  closed: ["open"],
};

const qs = (params: Record<string, string | boolean | undefined>) => {
  const search = new URLSearchParams();
  for (const [k, v] of Object.entries(params))
    if (v !== undefined && v !== "") search.set(k, String(v));
  const text = search.toString();
  return text ? `?${text}` : "";
};

export const convertLead = (leadId: string, body: { note?: string }) =>
  request<Client>(`/api/leads/${leadId}/convert`, { method: "POST", body });
export const listClients = (q?: string) =>
  request<{ items: Client[]; total: number }>(`/api/clients${qs({ q })}`);
export const getClient = (id: string) => request<ClientDetail>(`/api/clients/${id}`);
export const revertClient = (id: string, reason: string) =>
  request<Client>(`/api/clients/${id}/revert`, { method: "POST", body: { reason } });
export const getTimeline = (id: string) => request<TimelineItem[]>(`/api/clients/${id}/timeline`);
export const addNote = (id: string, summary: string) =>
  request(`/api/clients/${id}/history`, { method: "POST", body: { summary } });
export const listFeedback = (id: string) => request<Feedback[]>(`/api/clients/${id}/feedback`);
export const addFeedback = (id: string, body: Record<string, unknown>) =>
  request<Feedback>(`/api/clients/${id}/feedback`, { method: "POST", body });
export const updateFeedback = (id: string, feedbackId: string, body: Record<string, unknown>) =>
  request<Feedback>(`/api/clients/${id}/feedback/${feedbackId}`, { method: "PATCH", body });
export const caseStudy = (id: string) =>
  request<{ markdown: string; feedback_ids: string[] }>(`/api/clients/${id}/case-study`);
export const listProjects = (clientId?: string) =>
  request<Project[]>(`/api/projects${qs({ client_id: clientId })}`);
export const getProject = (id: string) => request<ProjectDetail>(`/api/projects/${id}`);
export const createProject = (clientId: string, body: Record<string, unknown>) =>
  request<ProjectDetail>(`/api/clients/${clientId}/projects`, { method: "POST", body });
export const updateProject = (id: string, body: Record<string, unknown>) =>
  request<ProjectDetail>(`/api/projects/${id}`, { method: "PATCH", body });
export const updateRequirement = (id: string, reqId: string, body: Record<string, unknown>) =>
  request<Requirement>(`/api/projects/${id}/requirements/${reqId}`, { method: "PATCH", body });
export const addRequirement = (id: string, title: string) =>
  request<Requirement>(`/api/projects/${id}/requirements`, { method: "POST", body: { title } });
export const updateMilestone = (id: string, msId: string, body: Record<string, unknown>) =>
  request<Milestone>(`/api/projects/${id}/milestones/${msId}`, { method: "PATCH", body });
export const listInvoices = (clientId?: string) =>
  request<Invoice[]>(`/api/invoices${qs({ client_id: clientId })}`);
export const createInvoice = (clientId: string, body: Record<string, unknown>) =>
  request<Invoice>(`/api/clients/${clientId}/invoices`, { method: "POST", body });
export const addPayment = (invoiceId: string, body: Record<string, unknown>) =>
  request<Invoice>(`/api/invoices/${invoiceId}/payments`, { method: "POST", body });
export const listTickets = (params: { client_id?: string; open_only?: boolean } = {}) =>
  request<Ticket[]>(`/api/support/tickets${qs(params)}`);
export const createTicket = (clientId: string, body: Record<string, unknown>) =>
  request<Ticket>(`/api/clients/${clientId}/tickets`, { method: "POST", body });
export const moveTicket = (ticketId: string, body: { status: string; resolution?: string }) =>
  request<Ticket>(`/api/support/tickets/${ticketId}/move`, { method: "POST", body });
export const listRenewals = (clientId?: string) =>
  request<Renewal[]>(`/api/support/renewals${qs({ client_id: clientId })}`);
export const createRenewal = (clientId: string, body: Record<string, unknown>) =>
  request<Renewal>(`/api/clients/${clientId}/renewals`, { method: "POST", body });
export const summarize = (clientId: string, question?: string) =>
  request<Summary>(`/api/clients/${clientId}/summary`, { method: "POST", body: { question } });
