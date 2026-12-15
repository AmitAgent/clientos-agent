"use client";

import { useState } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { Input } from "@/components/ui/input";
import { Badge, Empty, ErrorNote, Loading, type Tone } from "@/features/builder/ui";
import { listClients } from "@/features/clients/clients-client";

export const CLIENT_TONE: Record<string, Tone> = {
  active: "green",
  paused: "muted",
  former: "muted",
  reverted: "red",
};

/** 18B: every client, searchable. A lead becomes a client from its Lead tab ("Convert"). */
export function ClientsPage() {
  const [q, setQ] = useState("");
  const clients = useQuery({ queryKey: ["clients", q], queryFn: () => listClients(q.trim()) });
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Clients</h1>
        <div className="flex gap-3 text-sm">
          <Link href="/projects" className="underline">
            Projects
          </Link>
          <Link href="/support" className="underline">
            Support
          </Link>
        </div>
      </div>
      <Input
        aria-label="Search clients"
        placeholder="Search by name or notes"
        className="max-w-sm"
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      {clients.isPending && <Loading label="Loading clients" />}
      {clients.isError && <ErrorNote error={clients.error} />}
      {clients.data?.items.length === 0 && (
        <Empty>
          No clients yet. Convert an interested lead from its Lead tab to start a client record.
        </Empty>
      )}
      <ul className="divide-y rounded-lg border">
        {clients.data?.items.map((c) => (
          <li key={c.id} className="flex flex-wrap items-center justify-between gap-2 p-3">
            <Link href={`/clients/${c.id}`} className="font-medium hover:underline">
              {c.name}
            </Link>
            <span className="flex items-center gap-2 text-xs text-muted-foreground">
              <Badge tone={CLIENT_TONE[c.status] ?? "muted"}>{c.status}</Badge>
              client since {new Date(c.converted_at).toLocaleDateString()}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
