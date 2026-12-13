"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Badge, Empty, ErrorNote, Loading, type Tone } from "@/features/builder/ui";
import {
  listRenewals,
  listTickets,
  moveTicket,
  TICKET_MOVES,
  type Ticket,
} from "@/features/clients/clients-client";
import { useCan } from "@/lib/permissions";

const PRIORITY_TONE: Record<string, Tone> = { high: "red", normal: "blue", low: "muted" };

export function TicketRow({
  ticket,
  canEdit,
  onChange,
}: {
  ticket: Ticket;
  canEdit: boolean;
  onChange: () => unknown;
}) {
  const move = useMutation({
    mutationFn: (status: Ticket["status"]) => {
      const resolution =
        status === "resolved" ? (window.prompt("How was it resolved?") ?? undefined) : undefined;
      return moveTicket(ticket.id, { status, resolution });
    },
    onSuccess: onChange,
  });
  return (
    <li className="space-y-1 rounded-lg border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{ticket.title}</span>
        <Badge tone={PRIORITY_TONE[ticket.priority] ?? "muted"}>{ticket.priority}</Badge>
        <Badge tone="muted">{ticket.status.replace("_", " ")}</Badge>
        {ticket.client_name && (
          <Link href={`/clients/${ticket.client_id}`} className="text-xs underline">
            {ticket.client_name}
          </Link>
        )}
        <span className="text-xs text-muted-foreground">
          opened {new Date(ticket.opened_at).toLocaleDateString()}
        </span>
      </div>
      {ticket.resolution && <p className="text-xs">Resolution: {ticket.resolution}</p>}
      {canEdit && (
        <div className="flex flex-wrap gap-1">
          {TICKET_MOVES[ticket.status].map((s) => (
            <Button key={s} size="sm" variant="ghost" onClick={() => move.mutate(s)}>
              {s === "open" && ticket.status !== "open" ? "Reopen" : s.replace("_", " ")}
            </Button>
          ))}
        </div>
      )}
      {move.isError && <ErrorNote error={move.error} />}
    </li>
  );
}

/** 18F: open tickets and upcoming renewals across every client. */
export function SupportPage() {
  const queryClient = useQueryClient();
  const canEdit = useCan("records.edit");
  const tickets = useQuery({
    queryKey: ["support", "tickets"],
    queryFn: () => listTickets({ open_only: true }),
  });
  const renewals = useQuery({ queryKey: ["support", "renewals"], queryFn: () => listRenewals() });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["support"] });
  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-semibold">Support and maintenance</h1>
      <section className="space-y-3">
        <h2 className="text-lg font-medium">Open tickets</h2>
        {tickets.isPending && <Loading label="Loading tickets" />}
        {tickets.isError && <ErrorNote error={tickets.error} />}
        {tickets.data?.length === 0 && <Empty>No open tickets.</Empty>}
        <ul className="space-y-2">
          {tickets.data?.map((t) => (
            <TicketRow key={t.id} ticket={t} canEdit={canEdit} onChange={refresh} />
          ))}
        </ul>
      </section>
      <section className="space-y-3">
        <h2 className="text-lg font-medium">Renewals</h2>
        {renewals.data?.length === 0 && <Empty>No renewals recorded.</Empty>}
        <ul className="divide-y rounded-lg border text-sm">
          {renewals.data?.map((r) => (
            <li key={r.id} className="flex flex-wrap justify-between gap-2 p-3">
              <span>
                {r.renews_on} · {r.kind} · {r.description}
              </span>
              <Link href={`/clients/${r.client_id}`} className="underline">
                {r.client_name}
              </Link>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
