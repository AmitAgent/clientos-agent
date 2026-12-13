import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path?: string[] }> };

// Audit log (15B): read only, so GET is the only method forwarded.
export async function GET(request: Request, context: Context) {
  const { path = [] } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9_-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  const suffix = path.length ? `/${path.join("/")}` : "";
  return forward(request, `/audit-logs${suffix}`, new URL(request.url).search);
}
