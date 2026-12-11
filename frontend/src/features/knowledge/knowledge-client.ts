/** Browser-side client for the knowledge base (5B-5D). It calls the Next proxy, never FastAPI. */

import { ApiRequestError, request, toError } from "@/features/organizations/client";

export type DocStatus = "pending" | "indexing" | "indexed" | "failed";

export interface KnowledgeDocument {
  id: string;
  title: string;
  doc_type: string;
  industry: string | null;
  source: string;
  source_path: string | null;
  filename: string;
  file_format: string;
  size_bytes: number;
  pages: number | null;
  version: number;
  status: DocStatus;
  error: string | null;
  chunk_count: number;
  indexed_version: number | null;
  indexed_at: string | null;
  embedding_model: string | null;
  embedding_cost_usd: number | null;
  approved: boolean;
  approved_at: string | null;
  approved_by_id: string | null;
  needs_reindex: boolean;
  searchable: boolean;
  created_at: string;
  updated_at: string;
}

export interface KnowledgeConfig {
  embedding_provider: string;
  embedding_model: string | null;
  dimensions: number | null;
  vector_store: string;
  collection: string | null;
  available: boolean;
  problem: string | null;
  min_score: number;
  default_k: number;
  chunk_chars: number;
  chunk_overlap: number;
  max_upload_bytes: number;
  doc_types: string[];
  industries: string[];
}

export interface RetrievedChunk {
  chunk_id: string;
  document_id: string;
  title: string;
  doc_type: string;
  industry: string | null;
  heading: string;
  ordinal: number;
  text: string;
  score: number;
  citation: string;
}

export interface SearchResult {
  query: string;
  answerable: boolean;
  reason: "no_knowledge" | "below_threshold" | null;
  min_score: number;
  best_score: number | null;
  chunks: RetrievedChunk[];
  near_misses: RetrievedChunk[];
}

export interface SearchRequest {
  query: string;
  doc_type?: string;
  industry?: string;
  k?: number;
  min_score?: number;
}

export interface UploadFields {
  file: File;
  doc_type: string;
  title?: string;
  industry?: string;
}

const base = "/api/knowledge";

export const isActive = (doc: KnowledgeDocument) =>
  doc.status === "pending" || doc.status === "indexing";

export const getKnowledgeConfig = () => request<KnowledgeConfig>(`${base}/config`);
export const listDocuments = () =>
  request<{ items: KnowledgeDocument[]; total: number }>(`${base}/documents`);
export const setApproval = (id: string, approved: boolean) =>
  request<KnowledgeDocument>(`${base}/documents/${id}/approval`, {
    method: "POST",
    body: { approved },
  });
export const reindexDocument = (id: string) =>
  request<KnowledgeDocument>(`${base}/documents/${id}/reindex`, { method: "POST" });
export const deleteDocument = (id: string) =>
  request<void>(`${base}/documents/${id}`, { method: "DELETE" });
export const searchKnowledge = (body: SearchRequest) =>
  request<SearchResult>(`${base}/search`, { method: "POST", body });

export async function uploadDocument(fields: UploadFields): Promise<KnowledgeDocument> {
  const form = new FormData();
  form.append("file", fields.file);
  form.append("doc_type", fields.doc_type);
  if (fields.title) form.append("title", fields.title);
  if (fields.industry) form.append("industry", fields.industry);
  let response: Response;
  try {
    response = await fetch(`${base}/documents`, {
      method: "POST",
      body: form,
      headers: { Accept: "application/json" },
    });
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
  return data as KnowledgeDocument;
}

/** "pricing_policy" -> "Pricing policy" */
export const label = (id: string) => {
  const text = id.replaceAll("_", " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};
