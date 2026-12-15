import { forward } from "@/lib/proxy";

// Human intervention (12B, 12F): the queue and its filters.
const ALLOWED_PARAMS = ["status", "urgency", "organization_id", "limit"];

export async function GET(request: Request) {
  const incoming = new URL(request.url).searchParams;
  const outgoing = new URLSearchParams();
  for (const key of ALLOWED_PARAMS) {
    const value = incoming.get(key);
    if (value) outgoing.set(key, value);
  }
  return forward(request, "/interventions", `?${outgoing.toString()}`);
}
