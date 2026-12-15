import { forward } from "@/lib/proxy";

// Backend liveness for the status badge. Goes through the server so the browser
// never calls the backend directly (no CORS, no hardcoded localhost).
export async function GET(request: Request) {
  return forward(request, "/health");
}
