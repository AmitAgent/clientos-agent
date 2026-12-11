import { forward } from "@/lib/proxy";

// Drafts (8F): the list, filtered by campaign, organization or status.
const ALLOWED_PARAMS = [
  "campaign_id",
  "organization_id",
  "status",
  "include_history",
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
  return forward(request, "/drafts", `?${outgoing.toString()}`);
}
