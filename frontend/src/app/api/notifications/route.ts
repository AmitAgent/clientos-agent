import { forward } from "@/lib/proxy";

// Notifications (12E, 12F): the caller's own, newest first.
export async function GET(request: Request) {
  const incoming = new URL(request.url).searchParams;
  const outgoing = new URLSearchParams();
  for (const key of ["unread", "limit"]) {
    const value = incoming.get(key);
    if (value) outgoing.set(key, value);
  }
  return forward(request, "/notifications", `?${outgoing.toString()}`);
}
