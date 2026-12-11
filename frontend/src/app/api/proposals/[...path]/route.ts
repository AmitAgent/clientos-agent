import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path: string[] }> };

// Proposals (6K-6O): read, edit, override, status changes and HTML or PDF export.
async function handle(request: Request, context: Context) {
  const { path } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  return forward(request, `/proposals/${path.join("/")}`, new URL(request.url).search);
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
