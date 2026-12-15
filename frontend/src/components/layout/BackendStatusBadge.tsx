"use client";

import { useEffect, useState } from "react";

import { cn } from "@/lib/utils";

type Status = "checking" | "online" | "offline";

const POLL_MS = 15_000;

const STYLES: Record<Status, { dot: string; label: string }> = {
  checking: { dot: "bg-muted-foreground animate-pulse", label: "Checking backend…" },
  online: { dot: "bg-green-500", label: "Backend online" },
  offline: { dot: "bg-red-500", label: "Backend offline" },
};

export function BackendStatusBadge() {
  const [status, setStatus] = useState<Status>("checking");

  useEffect(() => {
    let cancelled = false;

    async function check() {
      try {
        const res = await fetch("/api/health", { cache: "no-store" });
        if (!res.ok) throw new Error("unhealthy");
        if (!cancelled) setStatus("online");
      } catch {
        if (!cancelled) setStatus("offline");
      }
    }

    void check();
    const id = setInterval(check, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  const { dot, label } = STYLES[status];
  return (
    <span
      role="status"
      data-status={status}
      className="inline-flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium"
    >
      <span className={cn("size-2 rounded-full", dot)} aria-hidden />
      {label}
    </span>
  );
}
