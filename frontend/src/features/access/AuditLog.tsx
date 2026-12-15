"use client";

/** Settings → Audit log (15B): owner only. Sensitive actions, newest first, and a check that no
 * entry was changed or removed since it was written. */

import { useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Badge, ErrorNote, Loading } from "@/features/builder/ui";
import { request } from "@/features/organizations/client";
import { Can } from "@/lib/permissions";

interface Entry {
  id: string;
  seq: number;
  occurred_at: string;
  actor_email: string | null;
  actor_role: string | null;
  action: string;
  action_label: string;
  target_type: string | null;
  target_id: string | null;
  summary: string;
  details: Record<string, unknown>;
  request_id: string | null;
}

interface Page {
  items: Entry[];
  next_before_seq: number | null;
  actions: Record<string, string>;
}

interface ChainReport {
  ok: boolean;
  checked: number;
  first_bad_seq: number | null;
  problem: string | null;
}

const selectClass = "h-9 rounded-md border border-input bg-background px-2 text-sm";

function AuditLogInner() {
  const [action, setAction] = useState("");
  const pages = useInfiniteQuery({
    queryKey: ["audit-logs", action],
    initialPageParam: null as number | null,
    queryFn: ({ pageParam }) => {
      const params = new URLSearchParams({ limit: "50" });
      if (action) params.set("action", action);
      if (pageParam) params.set("before_seq", String(pageParam));
      return request<Page>(`/api/audit-logs?${params}`);
    },
    getNextPageParam: (last) => last.next_before_seq,
  });
  const verify = useQuery({
    queryKey: ["audit-verify"],
    queryFn: () => request<ChainReport>("/api/audit-logs/verify"),
  });
  const actions = pages.data?.pages[0]?.actions ?? {};
  const items = pages.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <section className="mx-auto max-w-3xl space-y-4 rounded-lg border p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-lg font-semibold">Audit log</h2>
          <p className="text-sm text-muted-foreground">
            Approvals, overrides, suppression removals, exports, role changes and privacy requests.
            Entries cannot be edited or deleted.
          </p>
        </div>
        {verify.data ? (
          <Badge
            tone={verify.data.ok ? "green" : "red"}
            title={verify.data.problem ?? `${verify.data.checked} entries checked`}
          >
            {verify.data.ok
              ? `Chain intact (${verify.data.checked})`
              : `Tampering at #${verify.data.first_bad_seq}`}
          </Badge>
        ) : null}
      </div>
      <label className="flex items-center gap-2 text-sm">
        <span>Action</span>
        <select className={selectClass} value={action} onChange={(e) => setAction(e.target.value)}>
          <option value="">All</option>
          {Object.entries(actions).map(([key, text]) => (
            <option key={key} value={key}>
              {text}
            </option>
          ))}
        </select>
      </label>
      {pages.isPending ? (
        <Loading label="Loading the audit log" />
      ) : pages.isError ? (
        <ErrorNote error={pages.error} />
      ) : items.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing recorded yet.</p>
      ) : (
        <ol className="divide-y rounded-md border text-sm">
          {items.map((e) => (
            <li key={e.id} className="space-y-1 px-3 py-2">
              <div className="flex flex-wrap items-baseline gap-2">
                <span className="font-medium">{e.summary}</span>
                <span className="text-xs text-muted-foreground">
                  #{e.seq} · {new Date(e.occurred_at).toLocaleString()} ·{" "}
                  {e.actor_email ?? "system"}
                  {e.actor_role ? ` (${e.actor_role})` : ""}
                </span>
              </div>
              {e.target_type ? (
                <div className="text-xs text-muted-foreground">
                  {e.target_type} {e.target_id}
                </div>
              ) : null}
              {Object.keys(e.details).length ? (
                <pre className="overflow-x-auto rounded bg-muted p-2 text-xs">
                  {JSON.stringify(e.details, null, 2)}
                </pre>
              ) : null}
            </li>
          ))}
        </ol>
      )}
      {pages.hasNextPage ? (
        <Button
          variant="outline"
          size="sm"
          disabled={pages.isFetchingNextPage}
          onClick={() => void pages.fetchNextPage()}
        >
          Older entries
        </Button>
      ) : null}
    </section>
  );
}

export function AuditLog() {
  return (
    <Can permission="audit.view">
      <AuditLogInner />
    </Can>
  );
}
