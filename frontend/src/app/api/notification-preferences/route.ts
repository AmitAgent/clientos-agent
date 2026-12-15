import { forward } from "@/lib/proxy";

// Notification preferences (12E): the caller's own.
export async function GET(request: Request) {
  return forward(request, "/notification-preferences");
}

export async function PUT(request: Request) {
  return forward(request, "/notification-preferences");
}
