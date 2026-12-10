import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { apiFetch, ApiError } from "@/lib/api";
import { SESSION_COOKIE } from "@/lib/auth-constants";

const ALLOWED_PARAMS = [
  "q",
  "state",
  "industry",
  "source",
  "include_archived",
  "sort",
  "order",
  "limit",
  "offset",
];

function fail(status: number, code: string, message: string) {
  return NextResponse.json({ error: { code, message } }, { status });
}

/** Forwards the list query to FastAPI using the session cookie, which the browser cannot read. */
export async function GET(request: Request) {
  const token = (await cookies()).get(SESSION_COOKIE)?.value;
  if (!token) return fail(401, "not_authenticated", "Authentication required.");

  const incoming = new URL(request.url).searchParams;
  const outgoing = new URLSearchParams();
  for (const key of ALLOWED_PARAMS) {
    const value = incoming.get(key);
    if (value) outgoing.set(key, value);
  }

  try {
    const data = await apiFetch<unknown>(`/organizations?${outgoing.toString()}`, {
      headers: { Authorization: `Bearer ${token}` },
    });
    return NextResponse.json(data);
  } catch (err) {
    if (err instanceof ApiError) return fail(err.status || 502, err.code, err.message);
    throw err;
  }
}
