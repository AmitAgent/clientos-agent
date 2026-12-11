"use client";

import { useEffect, useState, type DragEvent } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Empty, ErrorNote, Loading, messageOf } from "@/features/builder/ui";
import {
  LeadDetail,
  StageBadge,
  labelOf,
  selectClass,
  useLeadRefresh,
  useOwners,
  useStages,
} from "@/features/leads/LeadDetail";
import {
  getLead,
  listLeads,
  moveLead,
  type Lead,
  type LeadFilters,
  type LeadStage,
} from "@/features/leads/lead-client";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 50;
const BOARD_LIMIT = 500;

type View = "board" | "table";

interface PendingMove {
  lead: Lead;
  stage: LeadStage;
}

/** Leads & CRM (7C): the pipeline as a board or a table, filters, and a drawer per lead. */
export function LeadsPage() {
  const router = useRouter();
  const params = useSearchParams();
  const view: View = params.get("view") === "table" ? "table" : "board";
  const openId = params.get("lead");

  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [owner, setOwner] = useState("");
  const [stageFilter, setStageFilter] = useState<LeadStage[]>([]);
  const [page, setPage] = useState(0);
  const [sort, setSort] = useState<LeadFilters["sort"]>("stage_changed_at");
  const [order, setOrder] = useState<LeadFilters["order"]>("desc");
  const [notice, setNotice] = useState<string | null>(null);
  const [pending, setPending] = useState<PendingMove | null>(null);

  useEffect(() => {
    const timer = setTimeout(() => setQ(search), 300);
    return () => clearTimeout(timer);
  }, [search]);
  useEffect(() => setPage(0), [q, owner, stageFilter, sort, order]);

  const stages = useStages();
  const owners = useOwners();
  const refresh = useLeadRefresh();

  const filters: LeadFilters = {
    stages: view === "table" ? stageFilter : [],
    owner,
    q,
    sort,
    order,
    limit: view === "board" ? BOARD_LIMIT : PAGE_SIZE,
    offset: view === "board" ? 0 : page * PAGE_SIZE,
  };
  const leads = useQuery({ queryKey: ["leads", filters], queryFn: () => listLeads(filters) });

  const setParam = (key: string, value: string | null) => {
    const next = new URLSearchParams(params.toString());
    if (value === null) next.delete(key);
    else next.set(key, value);
    const text = next.toString();
    router.replace(text ? `/leads?${text}` : "/leads");
  };

  const move = useMutation({
    mutationFn: ({ lead, stage, reason }: PendingMove & { reason?: string }) =>
      moveLead(lead.id, stage, reason),
    onSuccess: async (lead) => {
      setNotice(null);
      setPending(null);
      await refresh();
      return lead;
    },
    onError: (error) => setNotice(messageOf(error)),
  });

  /** Dropping a card: send it to the server, which checks the move; ask for a reason first
   * when the stage needs one. */
  const drop = (lead: Lead, stage: LeadStage) => {
    if (lead.stage === stage) return;
    const info = stages.data?.find((s) => s.stage === lead.stage);
    if (info?.reason_required_to.includes(stage)) {
      setPending({ lead, stage });
      return;
    }
    move.mutate({ lead, stage });
  };

  const visibleStages = (stages.data ?? []).filter(
    (s) => stageFilter.length === 0 || stageFilter.includes(s.stage),
  );

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Leads &amp; CRM</h1>
          <p className="text-sm text-muted-foreground">
            Every organization has one active lead. New organizations start at Discovered, and
            completed research and approved proposals move them on automatically.
          </p>
        </div>
        <div className="flex rounded-md border p-0.5" role="group" aria-label="View">
          {(["board", "table"] as const).map((v) => (
            <button
              key={v}
              type="button"
              aria-pressed={view === v}
              onClick={() => setParam("view", v === "board" ? null : v)}
              className={cn(
                "rounded px-3 py-1 text-sm capitalize",
                view === v ? "bg-accent font-medium" : "text-muted-foreground",
              )}
            >
              {v}
            </button>
          ))}
        </div>
      </div>

      <div className="flex flex-wrap items-end gap-3">
        <div className="space-y-1">
          <label htmlFor="lead-search" className="text-sm font-medium">
            Search
          </label>
          <Input
            id="lead-search"
            className="w-56"
            placeholder="Organization or city"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
        </div>
        <div className="space-y-1">
          <label htmlFor="lead-owner" className="text-sm font-medium">
            Owner
          </label>
          <select
            id="lead-owner"
            className={selectClass}
            value={owner}
            onChange={(event) => setOwner(event.target.value)}
          >
            <option value="">Anyone</option>
            <option value="none">Unassigned</option>
            {(owners.data ?? []).map((o) => (
              <option key={o.id} value={o.id}>
                {o.name}
              </option>
            ))}
          </select>
        </div>
        <fieldset className="space-y-1">
          <legend className="text-sm font-medium">Stages</legend>
          <div className="flex flex-wrap gap-1">
            {(stages.data ?? []).map((s) => {
              const on = stageFilter.includes(s.stage);
              return (
                <button
                  key={s.stage}
                  type="button"
                  aria-pressed={on}
                  onClick={() =>
                    setStageFilter((current) =>
                      on ? current.filter((x) => x !== s.stage) : [...current, s.stage],
                    )
                  }
                  className={cn(
                    "rounded-full border px-2 py-0.5 text-xs",
                    on ? "border-primary bg-accent font-medium" : "text-muted-foreground",
                  )}
                >
                  {s.label}
                  {leads.data && (
                    <span className="ml-1 text-muted-foreground">{leads.data.counts[s.stage]}</span>
                  )}
                </button>
              );
            })}
            {stageFilter.length > 0 && (
              <button
                type="button"
                className="px-2 text-xs underline"
                onClick={() => setStageFilter([])}
              >
                Clear
              </button>
            )}
          </div>
        </fieldset>
      </div>

      {notice && (
        <div
          role="alert"
          className="flex items-start justify-between gap-3 rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
        >
          <span>Move refused: {notice}</span>
          <button type="button" aria-label="Dismiss" onClick={() => setNotice(null)}>
            <X className="size-4" />
          </button>
        </div>
      )}

      {leads.isPending || stages.isPending ? (
        <Loading label="Loading leads" />
      ) : leads.isError ? (
        <ErrorNote error={leads.error} />
      ) : stages.isError ? (
        <ErrorNote error={stages.error} />
      ) : leads.data.total === 0 && stageFilter.length === 0 ? (
        <Empty>
          No leads yet. Add or discover organizations: each one gets a lead at Discovered. For
          organizations added before leads existed, run <code>make leads-backfill</code>.
        </Empty>
      ) : view === "board" ? (
        <Board
          columns={visibleStages.map((s) => ({ stage: s.stage, label: s.label }))}
          leads={leads.data.items}
          truncated={leads.data.total > leads.data.items.length}
          busyId={move.isPending ? (move.variables?.lead.id ?? null) : null}
          onOpen={(id) => setParam("lead", id)}
          onDrop={drop}
        />
      ) : (
        <LeadTable
          leads={leads.data.items}
          total={leads.data.total}
          page={page}
          onPage={setPage}
          sort={sort}
          order={order}
          onSort={(column) => {
            if (column === sort) setOrder(order === "asc" ? "desc" : "asc");
            else {
              setSort(column);
              setOrder(column === "name" ? "asc" : "desc");
            }
          }}
          onOpen={(id) => setParam("lead", id)}
        />
      )}

      {pending && (
        <ReasonDialog
          pending={pending}
          label={labelOf(stages.data, pending.stage)}
          busy={move.isPending}
          onCancel={() => setPending(null)}
          onConfirm={(reason) => move.mutate({ ...pending, reason })}
        />
      )}
      {openId && <LeadDrawer id={openId} onClose={() => setParam("lead", null)} />}
    </div>
  );
}

function Board({
  columns,
  leads,
  truncated,
  busyId,
  onOpen,
  onDrop,
}: {
  columns: { stage: LeadStage; label: string }[];
  leads: Lead[];
  truncated: boolean;
  busyId: string | null;
  onOpen: (id: string) => void;
  onDrop: (lead: Lead, stage: LeadStage) => void;
}) {
  const [over, setOver] = useState<LeadStage | null>(null);
  const byId = new Map(leads.map((l) => [l.id, l]));

  const handleDrop = (event: DragEvent, stage: LeadStage) => {
    event.preventDefault();
    setOver(null);
    const lead = byId.get(event.dataTransfer.getData("text/plain"));
    if (lead) onDrop(lead, stage);
  };

  return (
    <div className="space-y-2">
      {truncated && (
        <p className="text-xs text-muted-foreground">
          Showing the {leads.length} most recently moved leads. Use filters or the table to see the
          rest.
        </p>
      )}
      <div className="flex gap-3 overflow-x-auto pb-2" aria-label="Pipeline board">
        {columns.map((column) => {
          const cards = leads.filter((l) => l.stage === column.stage);
          return (
            <section
              key={column.stage}
              aria-label={column.label}
              onDragOver={(event) => {
                event.preventDefault();
                setOver(column.stage);
              }}
              onDragLeave={() => setOver((current) => (current === column.stage ? null : current))}
              onDrop={(event) => handleDrop(event, column.stage)}
              className={cn(
                "flex w-60 shrink-0 flex-col rounded-lg border bg-muted/40",
                over === column.stage && "ring-2 ring-primary",
              )}
            >
              <h2 className="flex items-center justify-between border-b px-3 py-2 text-sm font-medium">
                {column.label}
                <span className="text-xs text-muted-foreground">{cards.length}</span>
              </h2>
              <ul className="min-h-24 space-y-2 p-2">
                {cards.map((lead) => (
                  <li key={lead.id}>
                    <button
                      type="button"
                      draggable
                      onDragStart={(event) => {
                        event.dataTransfer.setData("text/plain", lead.id);
                        event.dataTransfer.effectAllowed = "move";
                      }}
                      onClick={() => onOpen(lead.id)}
                      className={cn(
                        "w-full cursor-grab rounded-md border bg-background p-2 text-left text-sm shadow-sm hover:border-primary",
                        busyId === lead.id && "opacity-50",
                      )}
                    >
                      <span className="block font-medium">{lead.organization.name}</span>
                      <span className="block text-xs text-muted-foreground">
                        {[lead.organization.city, lead.owner_name ?? "Unassigned"]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          );
        })}
      </div>
    </div>
  );
}

function LeadTable({
  leads,
  total,
  page,
  onPage,
  sort,
  order,
  onSort,
  onOpen,
}: {
  leads: Lead[];
  total: number;
  page: number;
  onPage: (page: number) => void;
  sort: LeadFilters["sort"];
  order: LeadFilters["order"];
  onSort: (column: LeadFilters["sort"]) => void;
  onOpen: (id: string) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const header = (column: LeadFilters["sort"], label: string) => (
    <button type="button" className="font-medium" onClick={() => onSort(column)}>
      {label}
      {sort === column ? (order === "asc" ? " ↑" : " ↓") : ""}
    </button>
  );
  if (leads.length === 0) return <Empty>No leads match these filters.</Empty>;
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <thead className="bg-muted/50 text-left">
            <tr>
              <th className="px-3 py-2">{header("name", "Organization")}</th>
              <th className="px-3 py-2 font-medium">Stage</th>
              <th className="px-3 py-2 font-medium">Owner</th>
              <th className="px-3 py-2 font-medium">Source</th>
              <th className="px-3 py-2">{header("stage_changed_at", "In stage since")}</th>
              <th className="px-3 py-2">{header("created_at", "Created")}</th>
            </tr>
          </thead>
          <tbody>
            {leads.map((lead) => (
              <tr key={lead.id} className="border-t hover:bg-muted/30">
                <td className="px-3 py-2">
                  <button
                    type="button"
                    className="text-left font-medium hover:underline"
                    onClick={() => onOpen(lead.id)}
                  >
                    {lead.organization.name}
                  </button>
                  {lead.organization.city && (
                    <span className="block text-xs text-muted-foreground">
                      {lead.organization.city}
                    </span>
                  )}
                </td>
                <td className="px-3 py-2">
                  <StageBadge stage={lead.stage} label={lead.stage_label} />
                </td>
                <td className="px-3 py-2">{lead.owner_name ?? "Unassigned"}</td>
                <td className="px-3 py-2">{lead.source}</td>
                <td className="px-3 py-2">
                  {new Date(lead.stage_changed_at).toLocaleDateString()}
                </td>
                <td className="px-3 py-2">{new Date(lead.created_at).toLocaleDateString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex items-center justify-between text-sm">
        <span className="text-muted-foreground">
          {total} lead{total === 1 ? "" : "s"}
        </span>
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            disabled={page === 0}
            onClick={() => onPage(page - 1)}
          >
            Previous
          </Button>
          <span>
            Page {page + 1} of {pages}
          </span>
          <Button
            variant="outline"
            size="sm"
            disabled={page + 1 >= pages}
            onClick={() => onPage(page + 1)}
          >
            Next
          </Button>
        </div>
      </div>
    </div>
  );
}

function ReasonDialog({
  pending,
  label,
  busy,
  onCancel,
  onConfirm,
}: {
  pending: PendingMove;
  label: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (reason: string) => void;
}) {
  const [reason, setReason] = useState("");
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <form
        role="dialog"
        aria-modal="true"
        aria-labelledby="reason-title"
        className="w-full max-w-md space-y-4 rounded-lg border bg-background p-5 shadow-lg"
        onSubmit={(event) => {
          event.preventDefault();
          onConfirm(reason);
        }}
      >
        <h2 id="reason-title" className="font-semibold">
          Move {pending.lead.organization.name} to {label}
        </h2>
        <div className="space-y-1">
          <label htmlFor="drop-reason" className="text-sm font-medium">
            Reason (required)
          </label>
          <Input
            id="drop-reason"
            autoFocus
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </div>
        <div className="flex justify-end gap-2">
          <Button type="button" variant="outline" size="sm" onClick={onCancel}>
            Cancel
          </Button>
          <Button type="submit" size="sm" disabled={busy || !reason.trim()}>
            Move
          </Button>
        </div>
      </form>
    </div>
  );
}

function LeadDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const lead = useQuery({ queryKey: ["lead", id], queryFn: () => getLead(id) });
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/30" onClick={onClose}>
      <aside
        role="dialog"
        aria-modal="true"
        aria-label="Lead"
        className="h-full w-full max-w-md overflow-y-auto border-l bg-background p-5 shadow-xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="mb-4 flex justify-end">
          <Button variant="ghost" size="sm" aria-label="Close" onClick={onClose}>
            <X className="size-4" />
          </Button>
        </div>
        {lead.isPending ? (
          <Loading label="Loading lead" />
        ) : lead.isError ? (
          <ErrorNote error={lead.error} />
        ) : (
          <LeadDetail lead={lead.data} showOrganization />
        )}
      </aside>
    </div>
  );
}
