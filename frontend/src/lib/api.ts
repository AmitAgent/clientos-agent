/**
 * The one typed API client for the FastAPI backend.
 *
 * Backend errors use the envelope { error: { code, message } } (see backend/app/core/errors.py);
 * they are surfaced here as ApiError. Network failures become ApiError with status 0.
 */

// API_URL is read at runtime on the server (containers, 15F); NEXT_PUBLIC_API_URL is the
// build-time fallback used in local development.
export const API_URL = (
  process.env.API_URL ??
  process.env.NEXT_PUBLIC_API_URL ??
  "http://127.0.0.1:8000"
).replace(/\/+$/, "");

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

interface ErrorEnvelope {
  error?: { code?: string; message?: string };
}

export interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  timeoutMs?: number;
}

export async function apiFetch<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, timeoutMs = 5000, headers, ...init } = options;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(body !== undefined ? { "Content-Type": "application/json" } : {}),
        ...headers,
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
      signal: controller.signal,
      cache: "no-store",
    });
  } catch (err) {
    const timedOut = err instanceof DOMException && err.name === "AbortError";
    throw new ApiError(
      0,
      timedOut ? "timeout" : "network_error",
      timedOut ? "The backend took too long to respond." : "Cannot reach the backend.",
    );
  } finally {
    clearTimeout(timer);
  }

  if (!response.ok) {
    let envelope: ErrorEnvelope = {};
    try {
      envelope = (await response.json()) as ErrorEnvelope;
    } catch {
      // Non-JSON error body: fall through to the generic message.
    }
    throw new ApiError(
      response.status,
      envelope.error?.code ?? "http_error",
      envelope.error?.message ?? `Request failed with status ${response.status}.`,
    );
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export interface HealthResponse {
  status: "ok";
}

export interface UserRead {
  id: string;
  email: string;
}

export interface TokenResponse {
  access_token: string;
  token_type?: string;
  expires_in: number;
}

export interface CurrentWorkspace {
  id: string;
  name: string;
  role: "owner" | "admin" | "sales" | "viewer";
  permissions: string[];
}

export const api = {
  health: () => apiFetch<HealthResponse>("/health"),
  login: (email: string, password: string) =>
    apiFetch<TokenResponse>("/auth/login", { method: "POST", body: { email, password } }),
  me: (token: string) =>
    apiFetch<UserRead>("/auth/me", { headers: { Authorization: `Bearer ${token}` } }),
  currentWorkspace: (token: string) =>
    apiFetch<CurrentWorkspace>("/workspaces/current", {
      headers: { Authorization: `Bearer ${token}` },
    }),
};
