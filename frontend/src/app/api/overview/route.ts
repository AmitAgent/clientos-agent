import { forward } from "@/lib/proxy";

// Overview dashboard metrics (14A).
export async function GET(request: Request) {
  return forward(request, "/overview");
}
