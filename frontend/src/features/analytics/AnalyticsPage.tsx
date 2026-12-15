"use client";

import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ErrorNote, Loading } from "@/features/builder/ui";
import { request } from "@/features/organizations/client";
import { useCan } from "@/lib/permissions";

/* Analytics (19A-19D): the funnel as stat tiles, the daily series as a two-line chart with a
 * hover crosshair and a table view, breakdowns as tables, and CSV export of each report. Colours:
 * the reference palette's validated slots 1 (blue) and 2 (orange), light and dark. */

interface Funnel {
  targets: number;
  contacted: number;
  replied: number;
  interested: number;
  converted: number;
  response_rate: number | null;
  interest_rate: number | null;
  conversion_rate: number | null;
}
interface SeriesRow {
  day: string;
  sent: number;
  replies: number;
  interested: number;
}
interface CampaignReport {
  funnel: Funnel;
  series: SeriesRow[];
  by_channel: {
    channel: string;
    sent: number;
    delivered: number;
    failed: number;
    bounced: number;
    replies: number;
    interested: number;
    reply_rate: number | null;
  }[];
  by_campaign: {
    campaign_id: string;
    name: string;
    contacted: number;
    replied: number;
    interested: number;
    response_rate: number | null;
  }[];
  by_template: {
    channel: string;
    template: string;
    contacted: number;
    replied: number;
    response_rate: number | null;
  }[];
}
interface CostReport {
  currencies: {
    currency: string;
    total: string;
    per_qualified_prospect: string | null;
    per_client: string | null;
  }[];
  by_category: { category: string; currency: string; total: string }[];
  qualified_prospects: number;
  clients: number;
}
interface QualityReport {
  classification: { classified: number; corrected: number; accuracy: number | null };
  opportunities: { accepted: number; rejected: number; acceptance_rate: number | null };
  proposals: { sent: number; won: number; acceptance_rate: number | null };
  guardrails: { draft_violation_rate: number | null; proposal_violation_rate: number | null };
  estimates: { mean_ratio: number | null; projects: unknown[] };
}

const pct = (v: number | null) => (v === null ? "–" : `${Math.round(v * 1000) / 10}%`);
const iso = (d: Date) => d.toISOString().slice(0, 10);

function query(params: Record<string, string>) {
  const search = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== ""));
  return search.toString();
}

function Tile({ label, value, note }: { label: string; value: string | number; note?: string }) {
  return (
    <div className="rounded-lg border p-3">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="text-2xl font-semibold tabular-nums">{value}</p>
      {note && <p className="text-xs text-muted-foreground">{note}</p>}
    </div>
  );
}

const SERIES = [
  { key: "sent", label: "Messages sent", color: "var(--viz-series-1)" },
  { key: "replies", label: "Replies", color: "var(--viz-series-2)" },
] as const;

function SeriesChart({ rows }: { rows: SeriesRow[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const [asTable, setAsTable] = useState(false);
  const width = 720;
  const height = 220;
  const pad = { left: 36, right: 12, top: 12, bottom: 24 };
  const max = Math.max(1, ...rows.flatMap((r) => [r.sent, r.replies]));
  const x = (i: number) =>
    pad.left + (rows.length <= 1 ? 0 : (i * (width - pad.left - pad.right)) / (rows.length - 1));
  const y = (v: number) => pad.top + (1 - v / max) * (height - pad.top - pad.bottom);
  const ticks = [0, Math.round(max / 2), max];
  const point = hover === null ? null : rows[hover];

  return (
    <section className="viz-root space-y-2" aria-labelledby="series-heading">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 id="series-heading" className="text-lg font-medium">
          Messages and replies per day
        </h2>
        <div className="flex items-center gap-4 text-xs">
          {SERIES.map((s) => (
            <span key={s.key} className="flex items-center gap-1.5">
              <span
                aria-hidden
                className="inline-block h-0.5 w-4 rounded"
                style={{ background: s.color }}
              />
              {s.label}
            </span>
          ))}
          <Button size="sm" variant="ghost" onClick={() => setAsTable(!asTable)}>
            {asTable ? "Show chart" : "Show table"}
          </Button>
        </div>
      </div>
      {asTable ? (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-muted-foreground">
              <th className="py-1">Day</th>
              <th>Sent</th>
              <th>Replies</th>
              <th>Interested</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {rows.map((r) => (
              <tr key={r.day} className="border-t">
                <td className="py-1">{r.day}</td>
                <td>{r.sent}</td>
                <td>{r.replies}</td>
                <td>{r.interested}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="relative">
          <svg
            viewBox={`0 0 ${width} ${height}`}
            className="w-full"
            role="img"
            aria-label="Messages sent and replies per day"
            onMouseLeave={() => setHover(null)}
            onMouseMove={(e) => {
              const box = e.currentTarget.getBoundingClientRect();
              const px = ((e.clientX - box.left) / box.width) * width;
              const step = (width - pad.left - pad.right) / Math.max(1, rows.length - 1);
              const i = Math.round((px - pad.left) / step);
              setHover(Math.min(rows.length - 1, Math.max(0, i)));
            }}
          >
            {ticks.map((t) => (
              <g key={t}>
                <line
                  x1={pad.left}
                  x2={width - pad.right}
                  y1={y(t)}
                  y2={y(t)}
                  stroke="var(--viz-grid)"
                  strokeWidth={1}
                />
                <text
                  x={pad.left - 6}
                  y={y(t) + 4}
                  textAnchor="end"
                  fontSize={10}
                  fill="var(--viz-text-secondary)"
                >
                  {t}
                </text>
              </g>
            ))}
            {[0, rows.length - 1].map((i) =>
              rows[i] ? (
                <text
                  key={i}
                  x={x(i)}
                  y={height - 6}
                  textAnchor={i === 0 ? "start" : "end"}
                  fontSize={10}
                  fill="var(--viz-text-secondary)"
                >
                  {rows[i].day}
                </text>
              ) : null,
            )}
            {SERIES.map((s) => (
              <polyline
                key={s.key}
                fill="none"
                stroke={s.color}
                strokeWidth={2}
                strokeLinejoin="round"
                strokeLinecap="round"
                points={rows.map((r, i) => `${x(i)},${y(r[s.key])}`).join(" ")}
              />
            ))}
            {point && hover !== null && (
              <g>
                <line
                  x1={x(hover)}
                  x2={x(hover)}
                  y1={pad.top}
                  y2={height - pad.bottom}
                  stroke="var(--viz-text-secondary)"
                  strokeWidth={1}
                  strokeDasharray="3 3"
                />
                {SERIES.map((s) => (
                  <circle
                    key={s.key}
                    cx={x(hover)}
                    cy={y(point[s.key])}
                    r={4}
                    fill={s.color}
                    stroke="var(--viz-surface)"
                    strokeWidth={2}
                  />
                ))}
              </g>
            )}
          </svg>
          {point && hover !== null && (
            <div
              role="status"
              className="pointer-events-none absolute top-2 rounded-md border bg-background px-2 py-1 text-xs shadow-sm"
              style={{
                left: `${(x(hover) / width) * 100}%`,
                transform: hover > rows.length / 2 ? "translateX(-105%)" : "translateX(5%)",
              }}
            >
              <p className="font-medium">{point.day}</p>
              <p>Sent {point.sent}</p>
              <p>Replies {point.replies}</p>
              <p>Interested {point.interested}</p>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function Table({
  caption,
  head,
  rows,
}: {
  caption: string;
  head: string[];
  rows: (string | number)[][];
}) {
  return (
    <div className="space-y-2">
      <h2 className="text-lg font-medium">{caption}</h2>
      {rows.length === 0 ? (
        <p className="text-sm text-muted-foreground">Nothing in this period.</p>
      ) : (
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-muted-foreground">
              {head.map((h) => (
                <th key={h} className="py-1 pr-3">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {rows.map((r, i) => (
              <tr key={i} className="border-t">
                {r.map((cell, j) => (
                  <td key={j} className="py-1 pr-3">
                    {cell}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

export function AnalyticsPage() {
  const queryClient = useQueryClient();
  const canSync = useCan("settings.manage");
  const today = new Date();
  const [start, setStart] = useState(iso(new Date(today.getTime() - 29 * 86400000)));
  const [end, setEnd] = useState(iso(today));
  const [channel, setChannel] = useState("");
  const params = useMemo(() => ({ start, end, channel }), [start, end, channel]);

  const campaigns = useQuery({
    queryKey: ["analytics", "campaigns", params],
    queryFn: () => request<CampaignReport>(`/api/analytics/campaigns?${query(params)}`),
  });
  const costs = useQuery({
    queryKey: ["analytics", "costs", start, end],
    queryFn: () => request<CostReport>(`/api/analytics/costs?${query({ start, end })}`),
  });
  const quality = useQuery({
    queryKey: ["analytics", "quality", start, end],
    queryFn: () => request<QualityReport>(`/api/analytics/quality?${query({ start, end })}`),
  });
  const sync = useMutation({
    mutationFn: () => request<{ added: number }>("/api/analytics/costs/sync", { method: "POST" }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["analytics", "costs"] }),
  });
  const exportUrl = (report: string) => `/api/analytics/export?${query({ ...params, report })}`;

  const f = campaigns.data?.funnel;
  return (
    <div className="space-y-8">
      <style>{`
        .viz-root { --viz-series-1: #257de0; --viz-series-2: #f47230; --viz-grid: #e5e5e5;
          --viz-text-secondary: #666666; --viz-surface: #ffffff; }
        :root[data-theme="dark"] .viz-root, .dark .viz-root { --viz-series-1: #338ced;
          --viz-series-2: #e76624; --viz-grid: #333333; --viz-text-secondary: #9c9c9c;
          --viz-surface: #191919; }
      `}</style>
      <h1 className="text-2xl font-semibold">Analytics</h1>

      <div className="flex flex-wrap items-end gap-3" role="group" aria-label="Filters">
        <label className="text-xs">
          From
          <Input type="date" value={start} onChange={(e) => setStart(e.target.value)} />
        </label>
        <label className="text-xs">
          To
          <Input type="date" value={end} onChange={(e) => setEnd(e.target.value)} />
        </label>
        <label className="text-xs">
          Channel
          <select
            className="block h-9 rounded-md border bg-transparent px-2 text-sm"
            value={channel}
            onChange={(e) => setChannel(e.target.value)}
          >
            <option value="">All</option>
            {[
              "email",
              "whatsapp",
              "sms",
              "voice",
              "linkedin",
              "form",
              "messenger",
              "instagram",
            ].map((c) => (
              <option key={c} value={c}>
                {c}
              </option>
            ))}
          </select>
        </label>
        <div className="flex flex-wrap gap-2 text-sm">
          {["series", "channels", "campaigns", "templates", "costs"].map((r) => (
            <a key={r} href={exportUrl(r)} className="underline" download>
              {r} CSV
            </a>
          ))}
        </div>
      </div>

      {campaigns.isPending && <Loading label="Loading analytics" />}
      {campaigns.isError && <ErrorNote error={campaigns.error} />}
      {f && campaigns.data && (
        <>
          <section className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5" aria-label="Funnel">
            <Tile
              label="Organizations contacted"
              value={f.contacted}
              note={`${f.targets} targets`}
            />
            <Tile label="Replied" value={f.replied} note={`${pct(f.response_rate)} response`} />
            <Tile
              label="Interested"
              value={f.interested}
              note={`${pct(f.interest_rate)} of contacted`}
            />
            <Tile
              label="Became clients"
              value={f.converted}
              note={`${pct(f.conversion_rate)} of contacted`}
            />
          </section>
          <SeriesChart rows={campaigns.data.series} />
          <Table
            caption="By channel"
            head={["Channel", "Sent", "Delivered", "Failed", "Bounced", "Replies", "Reply rate"]}
            rows={campaigns.data.by_channel.map((c) => [
              c.channel,
              c.sent,
              c.delivered,
              c.failed,
              c.bounced,
              c.replies,
              pct(c.reply_rate),
            ])}
          />
          <Table
            caption="By campaign"
            head={["Campaign", "Contacted", "Replied", "Interested", "Response rate"]}
            rows={campaigns.data.by_campaign.map((c) => [
              c.name,
              c.contacted,
              c.replied,
              c.interested,
              pct(c.response_rate),
            ])}
          />
          <Table
            caption="By template"
            head={["Channel", "Template", "Contacted", "Replied", "Response rate"]}
            rows={campaigns.data.by_template.map((t) => [
              t.channel,
              t.template,
              t.contacted,
              t.replied,
              pct(t.response_rate),
            ])}
          />
        </>
      )}

      <section className="space-y-3" aria-labelledby="cost-heading">
        <div className="flex items-center justify-between">
          <h2 id="cost-heading" className="text-lg font-medium">
            Costs
          </h2>
          {canSync && (
            <Button size="sm" variant="outline" onClick={() => sync.mutate()}>
              Update from usage
            </Button>
          )}
        </div>
        <p className="text-sm text-muted-foreground">
          Totals are per currency; nothing is converted. Qualified prospects:{" "}
          {costs.data?.qualified_prospects ?? "–"}, clients: {costs.data?.clients ?? "–"}.
        </p>
        {costs.isError && <ErrorNote error={costs.error} />}
        <div className="grid gap-3 sm:grid-cols-3">
          {costs.data?.currencies.map((c) => (
            <Tile
              key={c.currency}
              label={`Total ${c.currency}`}
              value={c.total}
              note={`${c.per_qualified_prospect ?? "–"} per qualified prospect · ${
                c.per_client ?? "–"
              } per client`}
            />
          ))}
        </div>
        <Table
          caption="By category"
          head={["Category", "Currency", "Total"]}
          rows={(costs.data?.by_category ?? []).map((c) => [c.category, c.currency, c.total])}
        />
      </section>

      <section className="space-y-3" aria-labelledby="quality-heading">
        <h2 id="quality-heading" className="text-lg font-medium">
          Quality
        </h2>
        {quality.isError && <ErrorNote error={quality.error} />}
        {quality.data && (
          <div className="grid gap-3 sm:grid-cols-3 lg:grid-cols-5">
            <Tile
              label="Classification accuracy"
              value={pct(quality.data.classification.accuracy)}
              note={`${quality.data.classification.corrected} of ${quality.data.classification.classified} corrected`}
            />
            <Tile
              label="Opportunities accepted"
              value={pct(quality.data.opportunities.acceptance_rate)}
            />
            <Tile
              label="Proposals won"
              value={pct(quality.data.proposals.acceptance_rate)}
              note={`${quality.data.proposals.sent} sent`}
            />
            <Tile
              label="Actual vs estimate"
              value={
                quality.data.estimates.mean_ratio === null
                  ? "–"
                  : `${quality.data.estimates.mean_ratio}×`
              }
              note={`${quality.data.estimates.projects.length} projects`}
            />
            <Tile
              label="Drafts with guardrail findings"
              value={pct(quality.data.guardrails.draft_violation_rate)}
            />
          </div>
        )}
      </section>
    </div>
  );
}
