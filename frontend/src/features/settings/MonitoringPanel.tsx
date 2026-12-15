"use client";

import { useQuery } from "@tanstack/react-query";

import { Badge, ErrorNote, Loading } from "@/features/builder/ui";
import { request } from "@/features/organizations/client";
import { useCan } from "@/lib/permissions";

interface Monitoring {
  at: string;
  jobs: {
    queued: number;
    running: number;
    failures_1h: number;
    failures_24h: number;
    oldest_queued_seconds: number;
    arq_queue_depth: number | null;
  };
  ai: { cost_today_usd: number; calls_today: number; failures_today: number };
  email: { sent_24h: number; bounced_24h: number; bounce_rate_24h: number };
  open_interventions: number;
  recent_failures: {
    id: string;
    type: string;
    error: string;
    attempts: number;
    finished_at: string | null;
  }[];
  budget: { daily_ai_budget_usd: number; spent_today_usd: number; share: number | null };
  providers: { name: string; state: string; healthy: boolean }[];
}

function Stat({ label, value, warn }: { label: string; value: string | number; warn?: boolean }) {
  return (
    <div className="rounded-md border p-2">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="flex items-center gap-1 text-lg font-semibold tabular-nums">
        {value}
        {warn && <Badge tone="red">check</Badge>}
      </p>
    </div>
  );
}

/** 19E: queue depth, failures, provider health and AI spend, refreshed every 30 seconds. */
export function MonitoringPanel() {
  const allowed = useCan("settings.manage");
  const data = useQuery({
    queryKey: ["monitoring"],
    queryFn: () => request<Monitoring>("/api/settings/monitoring"),
    refetchInterval: 30_000,
    enabled: allowed,
  });
  if (!allowed) return null;
  const m = data.data;
  return (
    <section className="mx-auto max-w-3xl space-y-3" aria-labelledby="monitoring-heading">
      <h2 id="monitoring-heading" className="text-lg font-medium">
        Monitoring
      </h2>
      {data.isPending && <Loading label="Loading monitoring" />}
      {data.isError && <ErrorNote error={data.error} />}
      {m && (
        <>
          <div className="grid gap-2 sm:grid-cols-4">
            <Stat
              label="Jobs waiting"
              value={m.jobs.queued}
              warn={m.jobs.oldest_queued_seconds > 600}
            />
            <Stat label="Jobs running" value={m.jobs.running} />
            <Stat
              label="Failures (24 h)"
              value={m.jobs.failures_24h}
              warn={m.jobs.failures_1h > 0}
            />
            <Stat label="Open interventions" value={m.open_interventions} />
            <Stat
              label="AI spend today"
              value={`$${m.budget.spent_today_usd.toFixed(2)} / $${m.budget.daily_ai_budget_usd}`}
              warn={(m.budget.share ?? 0) >= 0.8}
            />
            <Stat label="AI calls today" value={m.ai.calls_today} warn={m.ai.failures_today > 0} />
            <Stat
              label="Email bounce rate (24 h)"
              value={`${(m.email.bounce_rate_24h * 100).toFixed(1)}%`}
              warn={m.email.bounce_rate_24h > 0.05}
            />
            <Stat label="Emails sent (24 h)" value={m.email.sent_24h} />
          </div>
          <div className="space-y-1">
            <h3 className="text-sm font-medium">Providers</h3>
            {m.providers.length === 0 ? (
              <p className="text-sm text-muted-foreground">
                No provider calls since the last start.
              </p>
            ) : (
              <ul className="flex flex-wrap gap-2 text-sm">
                {m.providers.map((p) => (
                  <li key={p.name} className="flex items-center gap-1">
                    {p.name} <Badge tone={p.healthy ? "green" : "red"}>{p.state}</Badge>
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className="space-y-1">
            <h3 className="text-sm font-medium">Recent failures</h3>
            {m.recent_failures.length === 0 ? (
              <p className="text-sm text-muted-foreground">No failed jobs in the last 24 hours.</p>
            ) : (
              <ul className="space-y-1 text-sm">
                {m.recent_failures.map((f) => (
                  <li key={f.id}>
                    <span className="font-mono text-xs">{f.type}</span> after {f.attempts} tries:{" "}
                    {f.error || "no message"}
                    {f.finished_at && (
                      <span className="text-xs text-muted-foreground">
                        {" "}
                        ({new Date(f.finished_at).toLocaleString()})
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </>
      )}
    </section>
  );
}
