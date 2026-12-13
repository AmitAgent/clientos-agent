import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path?: string[] }> };

// Voice calls (16B-16F): list, read, cancel, and the script simulator.
async function handle(request: Request, context: Context) {
  const { path = [] } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  const suffix = path.length ? `/${path.join("/")}` : "";
  return forward(request, `/calls${suffix}`, new URL(request.url).search);
}

export const GET = handle;
export const POST = handle;
