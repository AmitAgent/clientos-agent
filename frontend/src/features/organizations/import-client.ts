/** Browser-side client for CSV import. It calls the Next proxy, never FastAPI. */

import { ApiRequestError, toError } from "@/features/organizations/client";

export const IMPORT_FIELDS = [
  { value: "name", label: "Name" },
  { value: "industry", label: "Industry" },
  { value: "website", label: "Website" },
  { value: "phone", label: "Phone" },
  { value: "country", label: "Country" },
  { value: "state", label: "State" },
  { value: "city", label: "City" },
  { value: "address", label: "Address" },
  { value: "notes", label: "Notes" },
  { value: "student_strength", label: "Student strength" },
  { value: "student_strength_source", label: "Strength source" },
  { value: "student_strength_verified_at", label: "Strength verified on" },
] as const;

export type ImportMapping = Record<string, string | null>;

export interface ImportRowResult {
  row: number;
  status: "valid" | "exists" | "invalid";
  message: string | null;
  data: Record<string, string>;
}

export interface ImportPreview {
  headers: string[];
  mapping: ImportMapping;
  total_rows: number;
  valid: number;
  exists: number;
  invalid: number;
  rows: ImportRowResult[];
  truncated: boolean;
}

export interface ImportResult {
  total: number;
  imported: number;
  existing: number;
  invalid: number;
  errors: { row: number; status: string; message: string | null }[];
}

export interface ImportJob {
  id: string;
  status: "queued" | "running" | "succeeded" | "failed";
  progress: number;
  result: ImportResult | null;
  error: string | null;
}

async function send<T>(path: string, init: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiRequestError(0, "network_error", "Cannot reach the server.");
  }
  if (response.status === 401) {
    window.location.assign("/api/auth/session-expired");
    throw new ApiRequestError(401, "not_authenticated", "Your session has expired.");
  }
  let data: unknown = null;
  try {
    data = await response.json();
  } catch {
    // Non-JSON body: handled by the generic error below.
  }
  if (!response.ok) throw toError(response.status, data);
  return data as T;
}

function formData(file: File, mapping?: ImportMapping): FormData {
  const form = new FormData();
  form.append("file", file);
  if (mapping) form.append("mapping", JSON.stringify(mapping));
  return form;
}

export const previewImport = (file: File, mapping?: ImportMapping) =>
  send<ImportPreview>("/api/imports/preview", { method: "POST", body: formData(file, mapping) });

export const startImport = (file: File, mapping?: ImportMapping) =>
  send<{ job_id: string; total_rows: number }>("/api/imports/commit", {
    method: "POST",
    body: formData(file, mapping),
  });

export const getImportJob = (id: string) =>
  send<ImportJob>(`/api/jobs/${id}`, { headers: { Accept: "application/json" } });
