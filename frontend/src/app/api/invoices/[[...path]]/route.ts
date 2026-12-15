import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path?: string[] }> };

// Clients, projects, billing and support (18A-18G).
async function handle(request: Request, context: Context) {
  const { path = [] } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  const suffix = path.length ? `/${path.join("/")}` : "";
  return forward(request, `/invoices${suffix}`, new URL(request.url).search);
}

export const GET = handle;
export const POST = handle;
export const PATCH = handle;
