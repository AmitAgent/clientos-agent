"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge, Empty, ErrorNote, Loading, messageOf, type Tone } from "@/features/builder/ui";
import {
  cancelCall,
  getCall,
  listCalls,
  OUTCOME_TEXT,
  simulateCall,
  STATUSES,
  type Call,
  type SimulateResult,
} from "@/features/calls/calls-client";
import { request } from "@/features/organizations/client";
import { useCan } from "@/lib/permissions";
import { cn } from "@/lib/utils";

const STATUS_TONE: Record<string, Tone> = {
  blocked: "red",
  queued: "muted",
  ringing: "blue",
  in_progress: "blue",
  completed: "green",
  no_answer: "amber",
  busy: "amber",
  failed: "red",
  cancelled: "muted",
};

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "");

function StatusBadge({ call }: { call: Call }) {
  return <Badge tone={STATUS_TONE[call.status] ?? "muted"}>{call.status.replace("_", " ")}</Badge>;
}

/** Calls (16F): every call attempt, blocked ones included, with why; the transcript and
 * recording of each; and a simulator to try the call script by typing, which calls nobody. */
export function CallsPage() {
  const router = useRouter();
  const params = useSearchParams();
  const selected = params.get("call");
  const [status, setStatus] = useState("");
  const calls = useQuery({
    queryKey: ["calls", status],
    queryFn: () => listCalls({ status }),
    refetchInterval: 15000,
  });

  const open = (id: string | null) =>
    router.replace(id ? `/communications/calls?call=${id}` : "/communications/calls", {
      scroll: false,
    });

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Calls</h1>
          <p className="text-sm text-muted-foreground">
            AI voice calls. Each call says it is automated and recorded; a stop request ends it and
            blocks the number everywhere. Calls are only placed when voice is switched on and every
            rule passes.
          </p>
        </div>
        <Link href="/communications" className="text-sm underline">
          Back to conversations
        </Link>
      </div>

      <select
        aria-label="Status"
        className="h-9 rounded-md border bg-background px-2 text-sm"
        value={status}
        onChange={(e) => setStatus(e.target.value)}
      >
        <option value="">All statuses</option>
        {STATUSES.map((s) => (
          <option key={s} value={s}>
            {s.replace("_", " ")}
          </option>
        ))}
      </select>

      <div className="grid gap-4 lg:grid-cols-[24rem_1fr]">
        <div className="space-y-2">
          {calls.isPending ? (
            <Loading label="Loading calls" />
          ) : calls.isError ? (
            <ErrorNote error={calls.error} />
          ) : calls.data.items.length === 0 ? (
            <Empty>No calls yet. Request one from a contact on an organization&apos;s page.</Empty>
          ) : (
            <ul className="space-y-2" aria-label="Calls">
              {calls.data.items.map((call) => (
                <li key={call.id}>
                  <button
                    type="button"
                    onClick={() => open(call.id)}
                    aria-current={selected === call.id}
                    className={cn(
                      "w-full rounded-md border p-3 text-left text-sm hover:bg-muted",
                      selected === call.id && "border-primary",
                    )}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-medium">{call.organization_name}</span>
                      <StatusBadge call={call} />
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {call.contact_name ?? "No contact"} · {call.to_number ?? "no number"} ·{" "}
                      {when(call.created_at)}
                    </p>
                    {call.outcome && (
                      <p className="text-xs">{OUTCOME_TEXT[call.outcome] ?? call.outcome}</p>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="space-y-4">
          {selected ? <CallView id={selected} /> : <Empty>Choose a call to see it.</Empty>}
          <Simulator />
        </div>
      </div>
    </div>
  );
}

function CallView({ id }: { id: string }) {
  const client = useQueryClient();
  const canCancel = useCan("outreach.approve");
  const call = useQuery({ queryKey: ["call", id], queryFn: () => getCall(id) });
  const cancel = useMutation({
    mutationFn: () => cancelCall(id),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["calls"] });
      void client.invalidateQueries({ queryKey: ["call", id] });
    },
  });
  if (call.isPending) return <Loading label="Loading the call" />;
  if (call.isError) return <ErrorNote error={call.error} />;
  const c = call.data;
  const failedRules = (c.decision.rules ?? []).filter((r) => !r.ok);
  return (
    <section className="space-y-3 rounded-md border p-4" aria-label="Call">
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-lg font-semibold">
          {c.organization_name} · {c.contact_name ?? "No contact"}
        </h2>
        <StatusBadge call={c} />
        {c.outcome && <Badge tone="violet">{OUTCOME_TEXT[c.outcome] ?? c.outcome}</Badge>}
      </div>
      <p className="text-sm text-muted-foreground">
        {c.purpose === "service" ? "Service call" : "Promotional call"} to {c.to_number ?? "-"}
        {c.duration_seconds != null && ` · ${c.duration_seconds}s`}
        {c.started_at && ` · started ${when(c.started_at)}`}
        {c.callback_at && ` · call back ${when(c.callback_at)}`}
      </p>
      {c.status === "queued" && canCancel && (
        <Button size="sm" variant="outline" onClick={() => cancel.mutate()}>
          Cancel call
        </Button>
      )}
      {cancel.isError && <ErrorNote error={cancel.error} />}
      {c.error && <p className="text-sm text-red-700">{c.error}</p>}

      {failedRules.length > 0 && (
        <div>
          <h3 className="text-sm font-medium">Why it was not placed</h3>
          <ul className="list-disc pl-5 text-sm">
            {failedRules.map((r) => (
              <li key={r.rule}>
                <span className="font-mono text-xs">{r.rule}</span>: {r.message}
              </li>
            ))}
          </ul>
        </div>
      )}

      {c.recording_url && (
        <div>
          <h3 className="text-sm font-medium">Recording</h3>
          <audio controls src={c.recording_url} className="w-full">
            <a href={c.recording_url}>Download the recording</a>
          </audio>
          {c.recording_expires_at && (
            <p className="text-xs text-muted-foreground">
              Kept until {when(c.recording_expires_at)}
            </p>
          )}
        </div>
      )}

      <Transcript turns={c.turns} />
      {c.communication_log_id && (
        <p className="text-xs text-muted-foreground">
          The person&apos;s words are in the conversation on the{" "}
          <Link className="underline" href={`/organizations/${c.organization_id}`}>
            organization&apos;s page
          </Link>
          , classified like any reply.
        </p>
      )}
    </section>
  );
}

function Transcript({ turns }: { turns: { speaker: string; text: string }[] }) {
  if (turns.length === 0) return <p className="text-sm text-muted-foreground">No transcript.</p>;
  return (
    <ol className="space-y-2" aria-label="Transcript">
      {turns.map((turn, i) => (
        <li
          key={i}
          className={cn(
            "max-w-[85%] rounded-md p-2 text-sm",
            turn.speaker === "agent" ? "bg-muted" : "ml-auto bg-blue-50 dark:bg-blue-950",
          )}
        >
          <span className="block text-xs text-muted-foreground">
            {turn.speaker === "agent" ? "AI" : "Them"}
          </span>
          {turn.text}
        </li>
      ))}
    </ol>
  );
}

interface OrgOption {
  id: string;
  name: string;
}

function Simulator() {
  const [q, setQ] = useState("");
  const [org, setOrg] = useState<OrgOption | null>(null);
  const [language, setLanguage] = useState<"en" | "hi">("en");
  const [lines, setLines] = useState("Yes, go ahead\nWe do it by hand\nHow much does it cost?");
  const [result, setResult] = useState<SimulateResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const orgs = useQuery({
    queryKey: ["org-search", q],
    queryFn: () =>
      request<{ items: OrgOption[] }>(
        `/api/organizations?q=${encodeURIComponent(q)}&limit=8&offset=0`,
      ),
    enabled: q.trim().length > 1,
  });

  const run = async () => {
    if (!org) return;
    setError(null);
    try {
      setResult(
        await simulateCall({
          organization_id: org.id,
          script: { language },
          lines: lines
            .split("\n")
            .map((l) => l.trim())
            .filter(Boolean),
        }),
      );
    } catch (e) {
      setError(messageOf(e));
    }
  };

  return (
    <section className="space-y-3 rounded-md border p-4" aria-label="Try the call script">
      <div>
        <h2 className="text-lg font-semibold">Try the call script</h2>
        <p className="text-sm text-muted-foreground">
          Type what the person says, one line per turn. Nobody is called.
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Input
          aria-label="Organization"
          placeholder="Search an organization"
          className="w-64"
          value={org ? org.name : q}
          onChange={(e) => {
            setOrg(null);
            setQ(e.target.value);
          }}
        />
        <select
          aria-label="Language"
          className="h-9 rounded-md border bg-background px-2 text-sm"
          value={language}
          onChange={(e) => setLanguage(e.target.value as "en" | "hi")}
        >
          <option value="en">English</option>
          <option value="hi">Hindi</option>
        </select>
      </div>
      {!org && orgs.data && orgs.data.items.length > 0 && (
        <ul className="rounded-md border text-sm">
          {orgs.data.items.map((o) => (
            <li key={o.id}>
              <button
                type="button"
                className="w-full px-2 py-1 text-left hover:bg-muted"
                onClick={() => setOrg(o)}
              >
                {o.name}
              </button>
            </li>
          ))}
        </ul>
      )}
      <textarea
        aria-label="What the person says"
        className="min-h-24 w-full rounded-md border bg-background p-2 text-sm"
        value={lines}
        onChange={(e) => setLines(e.target.value)}
      />
      <Button size="sm" onClick={() => void run()} disabled={!org}>
        Simulate
      </Button>
      {error && <p className="text-sm text-red-700">{error}</p>}
      {result && (
        <div className="space-y-2">
          <p className="text-sm">
            Outcome:{" "}
            <strong>{result.outcome ? OUTCOME_TEXT[result.outcome] : "Still talking"}</strong>
            {result.tools.length > 0 &&
              ` · ${result.tools.map((t) => `${t.tool} (${t.reason})`).join(", ")}`}
          </p>
          <Transcript turns={result.turns} />
        </div>
      )}
    </section>
  );
}
