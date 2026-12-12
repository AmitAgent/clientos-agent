import { forward } from "@/lib/proxy";

// Agent management (14C): the 13 agents and their configuration.
export async function GET(request: Request) {
  return forward(request, "/agents");
}
