import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path: string[] }> };

async function handle(request: Request, context: Context) {
  const { path } = await context.params;
  if (!path.every((segment) => /^[A-Za-z0-9-]+$/.test(segment))) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  const search = new URL(request.url).searchParams.get("limit");
  return forward(
    request,
    `/discovery/${path.join("/")}`,
    search && /^\d+$/.test(search) ? `?limit=${search}` : "",
  );
}

export const GET = handle;
export const POST = handle;
