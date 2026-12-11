import { forward } from "@/lib/proxy";

// Leads (7B): the pipeline list (stage may repeat) and starting a lead.
const ALLOWED_PARAMS = [
  "stage",
  "owner_id",
  "unassigned",
  "q",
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
    for (const value of incoming.getAll(key)) {
      if (value) outgoing.append(key, value);
    }
  }
  return forward(request, "/leads", `?${outgoing.toString()}`);
}

export async function POST(request: Request) {
  return forward(request, "/leads");
}
