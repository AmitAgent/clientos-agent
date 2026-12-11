import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path: string[] }> };

// Campaigns (8C, 8F): one campaign, its status, targets (preview, add, recheck, remove), draft
// generation and sending. Only the targets list takes query parameters.
const ALLOWED_PARAMS = ["status", "limit", "offset"];

async function handle(request: Request, context: Context) {
  const { path } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  const incoming = new URL(request.url).searchParams;
  const outgoing = new URLSearchParams();
  for (const key of ALLOWED_PARAMS) {
    const value = incoming.get(key);
    if (value) outgoing.set(key, value);
  }
  const search = outgoing.size ? `?${outgoing.toString()}` : "";
  return forward(request, `/campaigns/${path.join("/")}`, search);
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
export const DELETE = handle;
