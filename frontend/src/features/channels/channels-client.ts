/** Browser-side client for the post-MVP channels (17A-17D). It calls the Next proxy. */

import { request } from "@/features/organizations/client";

export type SmsTemplateStatus = "pending" | "registered" | "rejected";

export interface SmsTemplate {
  id: string;
  name: string;
  body: string;
  category: string;
  dlt_template_id: string | null;
  status: SmsTemplateStatus;
  channel_id: string | null;
  created_at: string;
}

export interface UnmatchedInbound {
  id: string;
  channel: string;
  sender: string;
  body: string;
  stop_request: boolean;
  received_at: string;
  resolved_at: string | null;
}

export interface Recorded {
  results: string[];
  communication_log_ids: string[];
}

export const PASTE_CHANNELS = [
  ["linkedin", "LinkedIn"],
  ["form", "Website form"],
  ["email", "Email"],
  ["whatsapp", "WhatsApp"],
  ["sms", "SMS"],
  ["voice", "Phone call"],
  ["messenger", "Messenger"],
  ["instagram", "Instagram"],
] as const;

export const CHANNEL_NAMES: Record<string, string> = Object.fromEntries(PASTE_CHANNELS);

export function listSmsTemplates(): Promise<SmsTemplate[]> {
  return request("/api/sms/templates");
}

export function createSmsTemplate(body: Partial<SmsTemplate>): Promise<SmsTemplate> {
  return request("/api/sms/templates", { method: "POST", body });
}

export function updateSmsTemplate(id: string, body: Partial<SmsTemplate>): Promise<SmsTemplate> {
  return request(`/api/sms/templates/${id}`, { method: "PATCH", body });
}

export function listUnmatched(): Promise<UnmatchedInbound[]> {
  return request("/api/communications/inbound");
}

export function assignUnmatched(id: string, contactId: string): Promise<Recorded> {
  return request(`/api/communications/inbound/${id}/assign`, {
    method: "POST",
    body: { contact_id: contactId },
  });
}

export function pasteReply(body: {
  contact_id: string;
  channel: string;
  body: string;
}): Promise<Recorded> {
  return request("/api/communications/paste", { method: "POST", body });
}
