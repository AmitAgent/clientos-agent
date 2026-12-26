import { forward } from "@/lib/proxy";

const ALLOWED_PARAMS = [
  "q",
  "state",
  "industry",
  "source",
  "strength_known",
  "min_students",
  "include_archived",
  "sort",
  "order",
  "limit",
  "offset",
];

export async function GET(request: Request) {
  const incoming = new URL(request.url).searchParams;
  const outgoing = new URLSearchParams();
  for (const key of ALLOWED_PARAMS) {
    const value = incoming.get(key);
    if (value) outgoing.set(key, value);
  }
  return forward(request, "/organizations", `?${outgoing.toString()}`);
}

export async function POST(request: Request) {
  return forward(request, "/organizations");
}
