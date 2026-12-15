import { forward } from "@/lib/proxy";

// Realtime (12D): a short-lived ticket for the WebSocket. The session token never reaches the
// browser; the ticket is only good for opening the socket, for about a minute.
export async function POST(request: Request) {
  return forward(request, "/realtime/ticket");
}
