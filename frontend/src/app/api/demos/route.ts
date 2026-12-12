import { forward } from "@/lib/proxy";

// Demos (12G): list, by organization or upcoming.
export async function GET(request: Request) {
  const incoming = new URL(request.url).searchParams;
  const outgoing = new URLSearchParams();
  for (const key of ["organization_id", "upcoming"]) {
    const value = incoming.get(key);
    if (value) outgoing.set(key, value);
  }
  return forward(request, "/demos", `?${outgoing.toString()}`);
}
