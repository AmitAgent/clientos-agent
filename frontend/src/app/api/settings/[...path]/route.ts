import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path: string[] }> };

// Settings (9F, 14B): integrations and their tests, the test email, and the send policy.
async function handle(request: Request, context: Context) {
  const { path } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9_-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  return forward(request, `/settings/${path.join("/")}`, new URL(request.url).search);
}

export const GET = handle;
export const POST = handle;
export const PUT = handle;
