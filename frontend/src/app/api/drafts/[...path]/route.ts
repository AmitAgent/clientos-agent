import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path: string[] }> };

// Drafts (8F, 8G): one draft, its history and send decisions; edit, approve (one or many),
// reject and queue.
async function handle(request: Request, context: Context) {
  const { path } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  return forward(request, `/drafts/${path.join("/")}`);
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
