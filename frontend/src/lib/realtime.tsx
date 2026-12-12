"use client";

/**
 * Realtime events (12D). One WebSocket per tab: it asks the Next proxy for a short-lived ticket
 * (the session token stays in its cookie), connects to the API's /ws, and turns events into
 * react-query invalidations so pages refetch what changed. It reconnects with exponential
 * backoff (1 s to 30 s, with jitter) and pings every 25 s. While it is not connected, `useLive()`
 * is false and pages poll instead (`pollWhenOffline`).
 */

import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { useQueryClient, type QueryClient } from "@tanstack/react-query";

export type RealtimeEvent = {
  type:
    | "notification.created"
    | "job.updated"
    | "agent_execution.updated"
    | "message.received"
    | "pipeline.updated";
  data: Record<string, unknown>;
  at: string;
};

type Listener = (event: RealtimeEvent) => void;

const LiveContext = createContext(false);
const listeners = new Set<Listener>();

/** True while the socket is open; pages poll when it is false. */
export function useLive() {
  return useContext(LiveContext);
}

/** A refetch interval that only applies while realtime is down. */
export function pollWhenOffline(live: boolean, ms = 30_000): number | false {
  return live ? false : ms;
}

/** Run a callback for each realtime event (for toasts and the like). */
export function useRealtimeEvent(listener: Listener) {
  const ref = useRef(listener);
  useEffect(() => {
    ref.current = listener;
  });
  useEffect(() => {
    const call: Listener = (event) => ref.current(event);
    listeners.add(call);
    return () => {
      listeners.delete(call);
    };
  }, []);
}

const INVALIDATE: Record<RealtimeEvent["type"], string[]> = {
  "notification.created": ["notifications", "interventions", "intervention", "intervention-counts"],
  "job.updated": ["job", "jobs"],
  "agent_execution.updated": ["agent-executions", "pipeline-run"],
  "pipeline.updated": ["pipeline-runs", "pipeline-run", "overview"],
  "message.received": [
    "conversations",
    "conversation",
    "interventions",
    "intervention",
    "overview",
  ],
};

function apply(queryClient: QueryClient, event: RealtimeEvent) {
  for (const key of INVALIDATE[event.type] ?? []) {
    void queryClient.invalidateQueries({ queryKey: [key] });
  }
  for (const listener of listeners) listener(event);
}

async function fetchTicket(): Promise<{ ticket: string; url: string } | null> {
  try {
    const response = await fetch("/api/realtime/ticket", { method: "POST" });
    if (!response.ok) return null;
    return (await response.json()) as { ticket: string; url: string };
  } catch {
    return null;
  }
}

export function RealtimeProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [live, setLive] = useState(false);

  useEffect(() => {
    let socket: WebSocket | null = null;
    let stopped = false;
    let attempt = 0;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let ping: ReturnType<typeof setInterval> | undefined;

    const schedule = () => {
      if (stopped) return;
      const delay = Math.min(30_000, 1000 * 2 ** attempt) * (0.75 + Math.random() / 2);
      attempt += 1;
      retry = setTimeout(connect, delay);
    };

    async function connect() {
      if (stopped || typeof WebSocket === "undefined") return;
      const found = await fetchTicket();
      if (stopped) return;
      if (!found) {
        schedule();
        return;
      }
      const ws = new WebSocket(`${found.url}?ticket=${encodeURIComponent(found.ticket)}`);
      socket = ws;
      ws.onmessage = (message) => {
        let event: { type: string } | null = null;
        try {
          event = JSON.parse(String(message.data)) as { type: string };
        } catch {
          return;
        }
        if (event.type === "ready") {
          attempt = 0;
          setLive(true);
          // Anything that changed while we were offline.
          void queryClient.invalidateQueries();
          return;
        }
        if (event.type in INVALIDATE) apply(queryClient, event as RealtimeEvent);
      };
      ws.onclose = () => {
        setLive(false);
        if (ping) clearInterval(ping);
        if (socket === ws) socket = null;
        schedule();
      };
      ws.onerror = () => ws.close();
      ping = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send("ping");
      }, 25_000);
    }

    void connect();
    return () => {
      stopped = true;
      if (retry) clearTimeout(retry);
      if (ping) clearInterval(ping);
      socket?.close();
    };
  }, [queryClient]);

  return <LiveContext.Provider value={live}>{children}</LiveContext.Provider>;
}
