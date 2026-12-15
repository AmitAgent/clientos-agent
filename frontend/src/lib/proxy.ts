import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { SESSION_COOKIE } from "@/lib/auth-constants";

// Server only: API_URL at runtime (containers, 15F), else the build-time NEXT_PUBLIC_API_URL.
const API_URL = process.env.API_URL ?? process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000";

function fail(status: number, code: string, message: string) {
  return NextResponse.json({ error: { code, message } }, { status });
}

/**
 * Forwards a request to FastAPI with the session cookie as a bearer token. Status codes and
 * error bodies pass through unchanged so the browser can show field-level errors. JSON and
 * multipart (file upload) bodies are supported; downloads (CSV, PDF) pass through byte for byte
 * and keep their file name.
 */
export async function forward(request: Request, backendPath: string, search = "") {
  const token = (await cookies()).get(SESSION_COOKIE)?.value;
  if (!token) return fail(401, "not_authenticated", "Authentication required.");

  const headers: Record<string, string> = {
    Authorization: `Bearer ${token}`,
    Accept: "*/*",
  };
  let body: BodyInit | undefined;
  if (request.method !== "GET" && request.method !== "DELETE") {
    const contentType = request.headers.get("content-type") ?? "";
    if (contentType.startsWith("multipart/form-data")) {
      body = await request.arrayBuffer();
      headers["Content-Type"] = contentType;
    } else {
      const text = await request.text();
      if (text) {
        body = text;
        headers["Content-Type"] = "application/json";
      }
    }
  }

  let upstream: Response;
  try {
    upstream = await fetch(`${API_URL}${backendPath}${search}`, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
    });
  } catch {
    return fail(502, "backend_unreachable", "Cannot reach the backend.");
  }

  if (upstream.status === 204) return new NextResponse(null, { status: 204 });
  const responseHeaders: Record<string, string> = {
    "Content-Type": upstream.headers.get("content-type") ?? "application/json",
  };
  const disposition = upstream.headers.get("content-disposition");
  if (disposition) responseHeaders["Content-Disposition"] = disposition;
  // 15D: the backend's request id and rate limit hints reach the browser.
  for (const name of ["x-request-id", "retry-after", "x-ratelimit-remaining"]) {
    const value = upstream.headers.get(name);
    if (value) responseHeaders[name] = value;
  }
  return new NextResponse(await upstream.arrayBuffer(), {
    status: upstream.status,
    headers: responseHeaders,
  });
}
