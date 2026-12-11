import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path: string[] }> };

// Leads (7B): one lead, its stage moves, owner, notes and timeline; the stage matrix and owners.
async function handle(request: Request, context: Context) {
  const { path } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  return forward(request, `/leads/${path.join("/")}`);
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
