import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path: string[] }> };

// The current workspace and its members (15A).
async function handle(request: Request, context: Context) {
  const { path } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9_-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  return forward(request, `/workspaces/${path.join("/")}`, new URL(request.url).search);
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
export const DELETE = handle;
