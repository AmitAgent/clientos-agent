"use client";

/**
 * Agent execution monitor (13F): pipeline runs with live node progress, the gate a run waits at,
 * cost and errors per run, and pause, cancel and retry. Updates arrive over realtime
 * (`pipeline.updated`, `agent_execution.updated`); pages poll while it is down.
 */

import { useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import {
  answerGate,
  getRun,
  listRuns,
  NODE_LABELS,
  runAction,
  STEPS,
  type Gate,
  type GateAnswer,
  type PipelineRun,
  type PipelineRunDetail,
  type RunStatus,
} from "@/features/agents/pipeline-client";
import { Badge, Empty, ErrorNote, Loading, type Tone } from "@/features/builder/ui";
import { pollWhenOffline, useLive } from "@/lib/realtime";
import { cn } from "@/lib/utils";

const STATUS_TONES: Record<RunStatus, Tone> = {
  queued: "muted",
  running: "blue",
  waiting: "amber",
  paused: "muted",
  failed: "red",
  budget_exceeded: "red",
  cancelled: "muted",
  succeeded: "green",
};
const STATUS_TEXT: Record<RunStatus, string> = {
  queued: "Queued",
  running: "Running",
  waiting: "Waiting for you",
  paused: "Paused",
  failed: "Failed",
  budget_exceeded: "Budget used up",
  cancelled: "Cancelled",
  succeeded: "Done",
};
const FILTERS = [
  ["", "All"],
  ["waiting", "Waiting"],
  ["running", "Running"],
  ["failed", "Failed"],
  ["succeeded", "Done"],
] as const;

const usd = (value: number) =>
  `$${value < 0.01 && value > 0 ? value.toFixed(4) : value.toFixed(2)}`;
const label = (node: string | null) => (node ? (NODE_LABELS[node] ?? node) : "-");
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "-");

export function ExecutionsPage() {
  const live = useLive();
  const router = useRouter();
  const params = useSearchParams();
  const selected = params.get("run");
  const [filter, setFilter] = useState("");

  const runs = useQuery({
    queryKey: ["pipeline-runs", filter],
    queryFn: () => listRuns(filter || undefined),
    refetchInterval: pollWhenOffline(live, 10_000),
  });

  function select(id: string) {
    router.replace(`/agents/executions?run=${id}`, { scroll: false });
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <Link href="/agents" className="text-sm text-muted-foreground hover:underline">
            Agent Management
          </Link>
          <h1 className="text-2xl font-semibold tracking-tight">Agent runs</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Each run takes one organization through research, the builder and, with a campaign, the
            first message. An Institute OS campaign skips the builder. It stops at every review for
            you.
          </p>
        </div>
        {runs.data && (
          <div className="flex gap-6 text-sm">
            <div>
              <p className="text-muted-foreground">AI spend today</p>
              <p className="font-medium">
                {usd(runs.data.spent_today_usd)} of {usd(runs.data.daily_budget_usd)}
              </p>
            </div>
            <div>
              <p className="text-muted-foreground">Active runs</p>
              <p className="font-medium">
                {runs.data.active} of {runs.data.max_concurrent}
              </p>
            </div>
          </div>
        )}
      </div>

      <div className="flex gap-1" role="tablist" aria-label="Filter runs">
        {FILTERS.map(([value, text]) => (
          <button
            key={value}
            type="button"
            role="tab"
            aria-selected={filter === value}
            onClick={() => setFilter(value)}
            className={cn(
              "rounded-md px-3 py-1.5 text-sm",
              filter === value
                ? "bg-accent font-medium"
                : "text-muted-foreground hover:bg-accent/60",
            )}
          >
            {text}
          </button>
        ))}
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
        <section aria-label="Runs">
          {runs.isLoading && <Loading label="Loading runs" />}
          {runs.error && <ErrorNote error={runs.error} />}
          {runs.data && runs.data.items.length === 0 && (
            <Empty>
              No runs yet. Start one from an organization&apos;s Overview tab (Run the pipeline).
            </Empty>
          )}
          <ul className="divide-y rounded-lg border">
            {runs.data?.items.map((run) => (
              <li key={run.id}>
                <button
                  type="button"
                  onClick={() => select(run.id)}
                  className={cn(
                    "flex w-full items-center justify-between gap-3 px-4 py-3 text-left text-sm hover:bg-accent/60",
                    selected === run.id && "bg-accent",
                  )}
                >
                  <span className="min-w-0">
                    <span className="block truncate font-medium">
                      {run.organization_name ?? "Organization"}
                    </span>
                    <span className="block text-xs text-muted-foreground">
                      {label(run.current_node)} · {usd(run.cost_usd)} · {when(run.created_at)}
                    </span>
                  </span>
                  <Badge tone={STATUS_TONES[run.status]}>{STATUS_TEXT[run.status]}</Badge>
                </button>
              </li>
            ))}
          </ul>
        </section>

        <section aria-label="Run detail">
          {selected ? (
            <RunDetail id={selected} live={live} />
          ) : (
            <Empty>Pick a run to see its progress, cost and errors.</Empty>
          )}
        </section>
      </div>
    </div>
  );
}

function RunDetail({ id, live }: { id: string; live: boolean }) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["pipeline-run", id],
    queryFn: () => getRun(id),
    refetchInterval: pollWhenOffline(live, 5_000),
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: ["pipeline-run", id] });
    void queryClient.invalidateQueries({ queryKey: ["pipeline-runs"] });
  };
  const control = useMutation({
    mutationFn: (action: "pause" | "cancel" | "retry") => runAction(id, action),
    onSuccess: refresh,
  });

  if (query.isLoading) return <Loading label="Loading the run" />;
  if (query.error) return <ErrorNote error={query.error} />;
  const run = query.data as PipelineRunDetail;
  const canPause = ["queued", "running", "waiting"].includes(run.status);
  const canCancel = !["cancelled", "succeeded"].includes(run.status);
  const canRetry = ["failed", "budget_exceeded", "paused"].includes(run.status);

  return (
    <div className="space-y-5 rounded-lg border p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Link
            href={`/organizations/${run.organization_id}`}
            className="text-lg font-semibold hover:underline"
          >
            {run.organization_name ?? "Organization"}
          </Link>
          <p className="text-sm text-muted-foreground">
            Started {when(run.started_at ?? run.created_at)}
            {run.finished_at && ` · finished ${when(run.finished_at)}`}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Badge tone={STATUS_TONES[run.status]}>{STATUS_TEXT[run.status]}</Badge>
          {run.control && <Badge tone="muted">{run.control} requested</Badge>}
        </div>
      </div>

      <Progress run={run} />

      <dl className="grid grid-cols-3 gap-3 text-sm">
        <div>
          <dt className="text-muted-foreground">Cost</dt>
          <dd className="font-medium">{usd(run.cost_usd)}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Model calls</dt>
          <dd className="font-medium">{run.llm_calls}</dd>
        </div>
        <div>
          <dt className="text-muted-foreground">Now at</dt>
          <dd className="font-medium">{label(run.current_node)}</dd>
        </div>
      </dl>

      {run.error && (
        <p
          role="alert"
          className="rounded-md border border-red-200 bg-red-50 p-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
        >
          {run.error}
        </p>
      )}

      {run.status === "waiting" && run.gate && (
        <GatePanel runId={run.id} gate={run.gate} onDone={refresh} />
      )}

      <div className="flex flex-wrap gap-2">
        {canRetry && (
          <Button size="sm" disabled={control.isPending} onClick={() => control.mutate("retry")}>
            {run.status === "paused" ? "Resume" : "Retry the failed step"}
          </Button>
        )}
        {canPause && (
          <Button
            size="sm"
            variant="outline"
            disabled={control.isPending}
            onClick={() => control.mutate("pause")}
          >
            Pause
          </Button>
        )}
        {canCancel && (
          <Button
            size="sm"
            variant="outline"
            disabled={control.isPending}
            onClick={() => {
              if (window.confirm("Cancel this run? It cannot be continued afterwards.")) {
                control.mutate("cancel");
              }
            }}
          >
            Cancel run
          </Button>
        )}
      </div>
      {control.error && <ErrorNote error={control.error} />}

      <details open className="text-sm">
        <summary className="cursor-pointer font-medium">History</summary>
        <ol className="mt-2 space-y-1">
          {[...run.history].reverse().map((event, n) => (
            <li key={`${event.at}-${n}`} className="flex gap-3">
              <span className="w-40 shrink-0 text-xs text-muted-foreground">
                {new Date(event.at).toLocaleTimeString()}
              </span>
              <span className="w-40 shrink-0">{label(event.node)}</span>
              <span className={cn(event.status === "failed" && "text-red-600")}>
                {event.status}
                {event.ms != null && ` · ${(event.ms / 1000).toFixed(1)} s`}
                {event.detail && ` · ${event.detail}`}
              </span>
            </li>
          ))}
        </ol>
      </details>

      <details className="text-sm">
        <summary className="cursor-pointer font-medium">
          Agent calls ({run.executions.length})
        </summary>
        <p className="mt-1 text-xs text-muted-foreground">
          Inputs and outputs stay in the database; email addresses and phone numbers are hidden
          here.
        </p>
        <div className="mt-2 overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="text-muted-foreground">
              <tr>
                <th className="py-1 pr-3 font-normal">Agent</th>
                <th className="py-1 pr-3 font-normal">Status</th>
                <th className="py-1 pr-3 font-normal">Model</th>
                <th className="py-1 pr-3 font-normal">Tokens</th>
                <th className="py-1 pr-3 font-normal">Cost</th>
                <th className="py-1 font-normal">Error</th>
              </tr>
            </thead>
            <tbody>
              {run.executions.map((e) => (
                <tr key={e.id} className="border-t align-top">
                  <td className="py-1 pr-3">{e.agent}</td>
                  <td className="py-1 pr-3">{e.status}</td>
                  <td className="py-1 pr-3">{e.model ?? "-"}</td>
                  <td className="py-1 pr-3">{e.input_tokens + e.output_tokens}</td>
                  <td className="py-1 pr-3">
                    {usd(e.cost_usd)}
                    {!e.cost_known && " ?"}
                  </td>
                  <td className="py-1 text-red-600">{e.error ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}

function Progress({ run }: { run: PipelineRun }) {
  const done = new Set(run.history.filter((e) => e.status === "done").map((e) => e.node));
  const failed = run.status === "failed" ? run.current_node : null;
  // An existing product's campaign skips the builder; without a campaign nothing is written or sent.
  const steps = run.options.product_key
    ? ["research", "classify", "validate", "outreach_draft", "send"]
    : run.options.campaign_id
      ? STEPS
      : STEPS.filter((s) => !["outreach_draft", "send"].includes(s));
  return (
    <ol className="flex flex-wrap gap-1" aria-label="Progress">
      {steps.map((step) => {
        const current = run.current_node === step && run.status === "running";
        return (
          <li
            key={step}
            className={cn(
              "rounded px-2 py-1 text-xs",
              done.has(step) && "bg-green-100 text-green-900 dark:bg-green-950 dark:text-green-200",
              current && "animate-pulse bg-blue-100 text-blue-900 dark:bg-blue-950",
              failed === step && "bg-red-100 text-red-900 dark:bg-red-950",
              !done.has(step) && !current && failed !== step && "bg-muted text-muted-foreground",
            )}
          >
            {label(step)}
          </li>
        );
      })}
    </ol>
  );
}

function GatePanel({ runId, gate, onDone }: { runId: string; gate: Gate; onDone: () => void }) {
  const [accept, setAccept] = useState<string[]>(
    (gate.opportunities ?? []).filter((o) => o.status === "accepted").map((o) => o.id),
  );
  const answer = useMutation({
    mutationFn: (body: GateAnswer) => answerGate(runId, body),
    onSuccess: onDone,
  });
  const actions = gate.actions ?? ["continue"];

  return (
    <div className="space-y-3 rounded-md border border-amber-300 bg-amber-50 p-4 text-sm dark:border-amber-900 dark:bg-amber-950/40">
      <p className="font-medium">{label(gate.gate)}</p>
      <p>{gate.message}</p>
      {gate.error && <p className="text-red-700 dark:text-red-300">{gate.error}</p>}
      {gate.reasons && gate.reasons.length > 0 && (
        <ul className="list-disc pl-5">
          {gate.reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
      {gate.opportunities && (
        <fieldset className="space-y-1">
          <legend className="mb-1 text-muted-foreground">Opportunities to build</legend>
          {gate.opportunities.map((o) => (
            <label key={o.id} className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={accept.includes(o.id)}
                onChange={(event) =>
                  setAccept((current) =>
                    event.target.checked ? [...current, o.id] : current.filter((i) => i !== o.id),
                  )
                }
              />
              {o.title}
            </label>
          ))}
        </fieldset>
      )}
      <div className="flex flex-wrap gap-2">
        {gate.opportunities ? (
          <Button
            size="sm"
            disabled={answer.isPending || accept.length === 0}
            onClick={() => answer.mutate({ action: "continue", accept })}
          >
            Accept {accept.length} and continue
          </Button>
        ) : (
          <Button
            size="sm"
            disabled={answer.isPending}
            onClick={() => answer.mutate({ action: "continue" })}
          >
            Continue
          </Button>
        )}
        {actions.includes("approve") && (
          <Button
            size="sm"
            variant="outline"
            disabled={answer.isPending}
            onClick={() => answer.mutate({ action: "continue", approve: true })}
          >
            Approve and continue
          </Button>
        )}
        {actions.includes("retry") && (
          <Button
            size="sm"
            variant="outline"
            disabled={answer.isPending}
            onClick={() => answer.mutate({ action: "retry" })}
          >
            Research again
          </Button>
        )}
      </div>
      {answer.error && <ErrorNote error={answer.error} />}
    </div>
  );
}
