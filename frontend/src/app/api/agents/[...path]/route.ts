import { NextResponse } from "next/server";

import { forward } from "@/lib/proxy";

type Context = { params: Promise<{ path: string[] }> };

// Agent management (14C): change one agent's configuration.
async function handle(request: Request, context: Context) {
  const { path } = await context.params;
  if (path.length !== 1 || !/^[a-z_]+$/.test(path[0])) {
    return NextResponse.json(
      { error: { code: "not_found", message: "Not found." } },
      { status: 404 },
    );
  }
  return forward(request, `/agents/${path[0]}`);
}

export const PATCH = handle;
