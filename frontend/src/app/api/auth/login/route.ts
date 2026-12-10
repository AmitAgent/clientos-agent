import { NextResponse } from "next/server";

import { api, ApiError } from "@/lib/api";
import { SESSION_COOKIE } from "@/lib/auth-constants";

function fail(status: number, code: string, message: string) {
  return NextResponse.json({ error: { code, message } }, { status });
}

export async function POST(request: Request) {
  let body: { email?: unknown; password?: unknown };
  try {
    body = await request.json();
  } catch {
    return fail(400, "bad_request", "Invalid request body.");
  }
  if (typeof body.email !== "string" || typeof body.password !== "string") {
    return fail(422, "validation_error", "Email and password are required.");
  }

  try {
    const token = await api.login(body.email, body.password);
    const response = NextResponse.json({ ok: true });
    response.cookies.set(SESSION_COOKIE, token.access_token, {
      httpOnly: true,
      sameSite: "lax",
      secure: process.env.NODE_ENV === "production",
      path: "/",
      maxAge: token.expires_in,
    });
    return response;
  } catch (err) {
    if (err instanceof ApiError) return fail(err.status || 502, err.code, err.message);
    throw err;
  }
}
