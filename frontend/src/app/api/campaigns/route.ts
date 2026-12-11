import { forward } from "@/lib/proxy";

// Campaigns (8C): the list and creating one.
export async function GET(request: Request) {
  return forward(request, "/campaigns");
}

export async function POST(request: Request) {
  return forward(request, "/campaigns");
}
