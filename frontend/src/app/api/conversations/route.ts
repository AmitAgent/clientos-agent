import { forward } from "@/lib/proxy";

// Conversations (11G): the unified inbox and its filters.
const ALLOWED_PARAMS = [
  "channel",
  "status",
  "attention",
  "paused",
  "has_drafts",
  "organization_id",
  "q",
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
  return forward(request, "/conversations", `?${outgoing.toString()}`);
}
