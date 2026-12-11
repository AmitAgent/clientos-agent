/** Browser-side client for organization and contact mutations. It calls the Next proxy, never FastAPI. */

export interface OrganizationDetail {
  id: string;
  name: string;
  industry: string | null;
  website: string | null;
  normalized_domain: string | null;
  country: string | null;
  state: string | null;
  city: string | null;
  address: string | null;
  phone_e164: string | null;
  source: string;
  source_ref: string | null;
  notes: string | null;
  archived_at: string | null;
  merged_into_id: string | null;
  merged_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface DuplicateCandidate {
  organization: OrganizationDetail;
  score: number;
  reasons: { code: string; message: string }[];
}

export type MergeSide = "winner" | "loser";

export interface MergeRecord {
  id: string;
  winner_id: string;
  loser_id: string;
  winner_name: string;
  loser_name: string;
  field_choices: Record<string, MergeSide>;
  contacts_moved: number;
  contacts_combined: number;
  aliases_added: string[];
  created_at: string;
  reverted_at: string | null;
}

export interface MergeResult {
  merge: MergeRecord;
  winner: OrganizationDetail;
  loser: OrganizationDetail;
  conflicts: string[];
}

export interface Contact {
  id: string;
  organization_id: string;
  name: string | null;
  role: string | null;
  email: string | null;
  phone: string | null;
  source: string;
  is_publicly_listed: boolean;
  is_decision_maker: boolean;
  email_validity: string;
  email_validity_reason?: string | null;
  email_role_account?: boolean;
}

export type OrganizationPayload = Record<string, string | null>;
export type ContactPayload = Record<string, string | boolean | null>;

export class ApiRequestError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
    public readonly fieldErrors: Record<string, string> = {},
  ) {
    super(message);
    this.name = "ApiRequestError";
  }
}

/** The backend sends messages like "Website is not a valid URL." without a field name. */
function fieldFromMessage(code: string, message: string): string | null {
  if (code === "duplicate_domain") return "website";
  const lower = message.toLowerCase();
  for (const field of ["website", "phone", "email", "name"]) {
    if (lower.startsWith(field)) return field;
  }
  return null;
}

export function toError(status: number, data: unknown): ApiRequestError {
  const body = (data ?? {}) as { error?: { code?: string; message?: string }; detail?: unknown };
  const code = body.error?.code ?? "request_failed";
  let message = body.error?.message ?? `Request failed with status ${status}.`;
  const fieldErrors: Record<string, string> = {};

  if (Array.isArray(body.detail)) {
    for (const item of body.detail as { loc?: unknown[]; msg?: string }[]) {
      const field = item.loc?.[item.loc.length - 1];
      if (typeof field === "string" && item.msg) fieldErrors[field] = item.msg;
    }
    message = "Please fix the highlighted fields.";
  } else {
    const field = fieldFromMessage(code, message);
    if (field) fieldErrors[field] = message;
  }
  return new ApiRequestError(status, code, message, fieldErrors);
}

export async function request<T>(
  path: string,
  init: { method?: string; body?: unknown } = {},
): Promise<T> {
  const hasBody = init.body !== undefined;
  let response: Response;
  try {
    response = await fetch(path, {
      method: init.method ?? "GET",
      headers: {
        Accept: "application/json",
        ...(hasBody ? { "Content-Type": "application/json" } : {}),
      },
      body: hasBody ? JSON.stringify(init.body) : undefined,
    });
  } catch {
    throw new ApiRequestError(0, "network_error", "Cannot reach the server.");
  }

  if (response.status === 401) {
    window.location.assign("/api/auth/session-expired");
    throw new ApiRequestError(401, "not_authenticated", "Your session has expired.");
  }
  if (response.status === 204) return undefined as T;

  let data: unknown = null;
  try {
    data = await response.json();
  } catch {
    // Non-JSON body: fall through to the generic error below.
  }
  if (!response.ok) throw toError(response.status, data);
  return data as T;
}

const base = "/api/organizations";

export const getOrganization = (id: string) => request<OrganizationDetail>(`${base}/${id}`);
export const createOrganization = (body: OrganizationPayload) =>
  request<OrganizationDetail>(base, { method: "POST", body });
export const updateOrganization = (id: string, body: OrganizationPayload) =>
  request<OrganizationDetail>(`${base}/${id}`, { method: "PATCH", body });
export const archiveOrganization = (id: string) =>
  request<OrganizationDetail>(`${base}/${id}/archive`, { method: "POST" });
export const unarchiveOrganization = (id: string) =>
  request<OrganizationDetail>(`${base}/${id}/unarchive`, { method: "POST" });

export const listContacts = (orgId: string) => request<Contact[]>(`${base}/${orgId}/contacts`);
export const createContact = (orgId: string, body: ContactPayload) =>
  request<Contact>(`${base}/${orgId}/contacts`, { method: "POST", body });
export const updateContact = (orgId: string, contactId: string, body: ContactPayload) =>
  request<Contact>(`${base}/${orgId}/contacts/${contactId}`, { method: "PATCH", body });
export const deleteContact = (orgId: string, contactId: string) =>
  request<void>(`${base}/${orgId}/contacts/${contactId}`, { method: "DELETE" });

export const getDuplicates = (id: string) =>
  request<{ duplicates: DuplicateCandidate[] }>(`${base}/${id}/duplicates`);
export const listMerges = (id: string) => request<MergeRecord[]>(`${base}/${id}/merges`);
export const mergeOrganizations = (
  winnerId: string,
  loserId: string,
  fields: Record<string, MergeSide>,
) =>
  request<MergeResult>(`${base}/${winnerId}/merge`, {
    method: "POST",
    body: { loser_id: loserId, fields },
  });
export const revertMerge = (mergeId: string) =>
  request<MergeResult>(`${base}/merges/${mergeId}/revert`, { method: "POST" });
