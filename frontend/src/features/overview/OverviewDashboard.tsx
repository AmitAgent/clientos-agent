"use client";

/**
 * Overview dashboard (14A): the MVP's numbers for the workspace, what needs the owner now, the lead
 * funnel and 14 days of messages. Definitions are in `backend/app/api/overview.py`.
 */

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { Empty, ErrorNote, Loading } from "@/features/builder/ui";
import { getOverview, type Overview } from "@/features/overview/overview-client";
import { pollWhenOffline, useLive } from "@/lib/realtime";

const percent = (value: number | null) =>
  value === null ? "–" : `${(value * 100).toFixed(value < 0.1 ? 1 : 0)}%`;

function Stat({ label, value, note }: { label: string; value: string | number; note?: string }) {
  return (
    <div className="rounded-lg border p-4">
      <p className="text-xs uppercase tracking-wide text-muted-foreground">{label}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums">{value}</p>
      {note ? <p className="mt-1 text-xs text-muted-foreground">{note}</p> : null}
    </div>
  );
}

function NeedsYou({ data }: { data: Overview["needs_you"] }) {
  const items = [
    { label: "Interventions open", count: data.interventions, href: "/intervention" },
    { label: "Drafts waiting for approval", count: data.drafts, href: "/campaigns" },
    {
      label: "Agent runs waiting for review",
      count: data.pipeline_runs,
      href: "/agents/executions",
    },
  ];
  return (
    <section className="rounded-lg border p-4">
      <h2 className="font-medium">Needs you</h2>
      <ul className="mt-3 space-y-2 text-sm">
        {items.map((item) => (
          <li key={item.label} className="flex items-center justify-between">
            <Link href={item.href} className="underline-offset-2 hover:underline">
              {item.label}
            </Link>
            <span
              className={
                item.count > 0
                  ? "rounded-full bg-amber-100 px-2 font-medium text-amber-900 tabular-nums dark:bg-amber-900/40 dark:text-amber-100"
                  : "text-muted-foreground tabular-nums"
              }
            >
              {item.count}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Funnel({ data }: { data: Overview["funnel"] }) {
  const max = Math.max(1, ...data.map((row) => row.count));
  const total = data.reduce((sum, row) => sum + row.count, 0);
  return (
    <section className="rounded-lg border p-4">
      <h2 className="font-medium">Leads by stage</h2>
      {total === 0 ? (
        <p className="mt-3 text-sm text-muted-foreground">No leads yet.</p>
      ) : (
        <ul className="mt-3 space-y-1.5" aria-label="Leads by stage">
          {data.map((row) => (
            <li
              key={row.stage}
              className="grid grid-cols-[9rem_1fr_2.5rem] items-center gap-2 text-sm"
            >
              <span className="truncate text-muted-foreground">{row.label}</span>
              <span className="h-3 rounded bg-muted">
                <span
                  className="block h-3 rounded bg-blue-600 dark:bg-blue-500"
                  style={{ width: `${(row.count / max) * 100}%` }}
                />
              </span>
              <span className="text-right tabular-nums">{row.count}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Activity({ data }: { data: Overview["activity"] }) {
  const max = Math.max(1, ...data.map((d) => Math.max(d.sent, d.replies)));
  const any = data.some((d) => d.sent || d.replies);
  return (
    <section className="rounded-lg border p-4">
      <div className="flex items-center justify-between">
        <h2 className="font-medium">Messages, last 14 days</h2>
        <div className="flex gap-3 text-xs text-muted-foreground">
          <span className="flex items-center gap-1">
            <span className="size-2 rounded-sm bg-blue-600 dark:bg-blue-500" /> Sent
          </span>
          <span className="flex items-center gap-1">
            <span className="size-2 rounded-sm bg-emerald-600 dark:bg-emerald-500" /> Replies
          </span>
        </div>
      </div>
      {!any ? (
        <p className="mt-3 text-sm text-muted-foreground">No messages in the last 14 days.</p>
      ) : (
        <div className="mt-4 flex h-32 items-end gap-1" role="img" aria-label="Messages per day">
          {data.map((d) => (
            <div
              key={d.day}
              className="flex h-full flex-1 items-end justify-center gap-0.5"
              title={`${d.day}: ${d.sent} sent, ${d.replies} replies`}
            >
              <span
                className="w-1/2 rounded-t bg-blue-600 dark:bg-blue-500"
                style={{ height: `${(d.sent / max) * 100}%` }}
              />
              <span
                className="w-1/2 rounded-t bg-emerald-600 dark:bg-emerald-500"
                style={{ height: `${(d.replies / max) * 100}%` }}
              />
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

export function OverviewDashboard() {
  const live = useLive();
  const query = useQuery({
    queryKey: ["overview"],
    queryFn: getOverview,
    refetchInterval: pollWhenOffline(live, 60_000),
  });
  if (query.isPending) return <Loading label="Loading the overview" />;
  if (query.isError) return <ErrorNote error={query.error} />;
  const data = query.data;
  const m = data.messages;
  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Overview</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          How outreach is going in this workspace.
        </p>
      </div>
      {data.organizations === 0 ? (
        <Empty>
          No organizations yet.{" "}
          <Link href="/organizations" className="underline">
            Add or discover organizations
          </Link>{" "}
          to get started.
        </Empty>
      ) : null}
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Stat label="Organizations" value={data.organizations} />
        <Stat label="Researched" value={data.researched} />
        <Stat label="Contacted" value={data.contacted} note={`${m.sent} messages sent`} />
        <Stat
          label="Delivery rate"
          value={percent(m.delivery_rate)}
          note={`${m.delivered} delivered of ${m.sent}`}
        />
        <Stat label="Bounce rate" value={percent(m.bounce_rate)} note={`${m.bounced} bounced`} />
        <Stat
          label="Replies"
          value={data.replies}
          note={`from ${data.organizations_replied} organizations`}
        />
        <Stat label="Interested" value={data.interested} note="Interested or further" />
        <Stat label="Demos" value={data.demos.total} note={`${data.demos.upcoming} upcoming`} />
      </div>
      <div className="grid gap-4 lg:grid-cols-3">
        <NeedsYou data={data.needs_you} />
        <div className="lg:col-span-2">
          <Activity data={data.activity} />
        </div>
      </div>
      <Funnel data={data.funnel} />
    </div>
  );
}
