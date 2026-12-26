"use client";

import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { textareaClass } from "@/components/ui/field";
import {
  getResearch,
  getResearchRun,
  isActive,
  listNeedsConfirmation,
  listResearchClaims,
  listResearchRuns,
  reviewClaim,
  startResearch,
  type Claim,
  type ClaimReview,
  type ClaimStatus,
  type Profile,
  type ResearchRun,
} from "@/features/research/research-client";
import { cn } from "@/lib/utils";

const POLL_MS = 1500;

const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong.";

const percent = (value: number | null | undefined) =>
  value === null || value === undefined ? "–" : `${Math.round(value * 100)}%`;

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "–");

// Status badges, in the order the groups are shown.
const STATUS: Record<ClaimStatus, { label: string; className: string; hint: string }> = {
  sourced: {
    label: "Sourced",
    className: "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-200",
    hint: "Quoted from the organization's own page.",
  },
  inferred: {
    label: "Inferred",
    className: "bg-violet-100 text-violet-800 dark:bg-violet-950 dark:text-violet-200",
    hint: "Concluded from sourced facts, not stated directly.",
  },
  assumption: {
    label: "Assumption",
    className: "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
    hint: "Plausible but not stated anywhere.",
  },
  unverified: {
    label: "Unverified",
    className: "bg-muted text-muted-foreground",
    hint: "The quote could not be found on the page.",
  },
  confirmed: {
    label: "Confirmed",
    className: "bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-200",
    hint: "Checked by a person.",
  },
  rejected: {
    label: "Rejected",
    className: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200",
    hint: "Marked wrong by a person.",
  },
};
const STATUS_ORDER = Object.keys(STATUS) as ClaimStatus[];

const RUN_LABEL = { queued: "Queued", running: "Running", succeeded: "Done", failed: "Failed" };

export function StatusBadge({ status }: { status: ClaimStatus }) {
  const style = STATUS[status];
  return (
    <span
      title={style.hint}
      className={cn("rounded-full px-2 py-0.5 text-xs font-medium", style.className)}
    >
      {style.label}
    </span>
  );
}

export function ResearchTab({ orgId, readOnly }: { orgId: string; readOnly: boolean }) {
  const queryClient = useQueryClient();
  const [startError, setStartError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  const overview = useQuery({
    queryKey: ["research", orgId],
    queryFn: () => getResearch(orgId),
    refetchInterval: (query) => (isActive(query.state.data?.active_run) ? POLL_MS : false),
  });
  const claims = useQuery({
    queryKey: ["research-claims", orgId],
    queryFn: () => listResearchClaims(orgId),
  });
  const pending = useQuery({
    queryKey: ["research-needs", orgId],
    queryFn: () => listNeedsConfirmation(orgId),
  });

  function refreshAll() {
    for (const key of ["research", "research-claims", "research-needs", "research-runs"]) {
      void queryClient.invalidateQueries({ queryKey: [key, orgId] });
    }
    void queryClient.invalidateQueries({ queryKey: ["organization", orgId, "contacts"] });
  }

  // When a run in progress finishes, reload the claims, the review list and the history.
  const wasActive = useRef(false);
  const active = overview.data?.active_run ?? null;
  useEffect(() => {
    if (active) wasActive.current = true;
    else if (wasActive.current) {
      wasActive.current = false;
      refreshAll();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);

  async function run() {
    setStarting(true);
    setStartError(null);
    try {
      await startResearch(orgId);
      await queryClient.invalidateQueries({ queryKey: ["research", orgId] });
      await queryClient.invalidateQueries({ queryKey: ["research-runs", orgId] });
    } catch (error) {
      setStartError(messageOf(error));
    } finally {
      setStarting(false);
    }
  }

  if (overview.isPending) {
    return (
      <div
        className="h-40 animate-pulse rounded-lg bg-muted"
        role="status"
        aria-label="Loading research"
      />
    );
  }
  if (overview.isError) {
    return (
      <div role="alert" className="rounded-lg border p-6 text-sm">
        <p className="font-medium">Could not load research</p>
        <p className="mt-1 text-muted-foreground">{messageOf(overview.error)}</p>
        <Button
          className="mt-3"
          variant="outline"
          size="sm"
          onClick={() => void overview.refetch()}
        >
          Try again
        </Button>
      </div>
    );
  }

  const data = overview.data;
  const profile = data.profile;
  const latest = data.latest_run;
  const hasResearch = profile?.last_researched_at != null;

  return (
    <div className="space-y-8">
      <section className="space-y-3" aria-label="Research status">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="text-lg font-semibold">Research</h2>
            <p className="text-sm text-muted-foreground">
              {hasResearch
                ? `Last researched ${when(profile?.last_researched_at ?? null)}.`
                : "Read the organization's own website and collect sourced facts about it."}
            </p>
          </div>
          <Button
            onClick={() => void run()}
            disabled={readOnly || starting || active !== null}
            title={readOnly ? "Merged organizations are read-only." : undefined}
          >
            {active ? "Researching..." : hasResearch ? "Run research again" : "Run research"}
          </Button>
        </div>
        {startError && (
          <p role="alert" className="text-sm text-red-600">
            {startError}
          </p>
        )}
        {active && <RunProgress run={active} />}
        {!active && latest?.status === "failed" && (
          <p role="alert" className="rounded-md border border-red-200 p-3 text-sm text-red-700">
            The last run failed: {latest.error ?? "unknown error"}
          </p>
        )}
        {profile?.stale && !active && (
          <p className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
            This research is more than {data.stale_after_days} days old. Run it again to refresh it.
          </p>
        )}
        {latest && !active && latest.warnings.length > 0 && (
          <ul className="space-y-1 text-sm text-muted-foreground">
            {latest.warnings.map((warning) => (
              <li key={warning}>Note: {warning}</li>
            ))}
          </ul>
        )}
      </section>

      {profile && hasResearch && <ProfileSummary profile={profile} />}

      <ClaimsSection
        orgId={orgId}
        claims={claims.data?.items ?? []}
        loading={claims.isPending}
        error={claims.isError ? messageOf(claims.error) : null}
        reasons={new Map((pending.data?.items ?? []).map((item) => [item.claim.id, item.reasons]))}
        needsCount={data.needs_confirmation_count}
        readOnly={readOnly}
        onChanged={refreshAll}
      />

      <RunHistory orgId={orgId} />
    </div>
  );
}

function RunProgress({ run }: { run: ResearchRun }) {
  return (
    <div className="space-y-1" role="status" aria-live="polite">
      <div className="flex justify-between text-sm">
        <span>{run.status_message}</span>
        <span className="text-muted-foreground">{run.progress}%</span>
      </div>
      <div className="h-2 overflow-hidden rounded-full bg-muted">
        <div
          className="h-full bg-primary transition-all"
          style={{ width: `${Math.max(3, run.progress)}%` }}
        />
      </div>
    </div>
  );
}

// --- Profile ------------------------------------------------------------------------------------

function ProfileSummary({ profile }: { profile: Profile }) {
  const size =
    profile.size_min !== null && profile.size_max !== null
      ? `${profile.size_min.toLocaleString()}${
          profile.size_max !== profile.size_min ? `–${profile.size_max.toLocaleString()}` : ""
        } ${profile.size_unit ?? ""}`
      : "Unknown";
  const industry =
    profile.industry && profile.industry !== "unknown"
      ? [profile.industry_label, profile.sub_industry_label].filter(Boolean).join(" · ")
      : "Unknown";

  return (
    <section className="space-y-4 rounded-lg border p-4" aria-labelledby="profile-heading">
      <h3 id="profile-heading" className="text-sm font-medium">
        Profile
      </h3>
      <dl className="grid gap-4 text-sm sm:grid-cols-4">
        <Fact label="Industry" value={industry} detail={percent(profile.industry_confidence)} />
        <Fact
          label="Size"
          value={size}
          detail={profile.size_basis === "assumed" ? "estimate" : (profile.size_basis ?? undefined)}
        />
        <Fact
          label="Digital maturity"
          value={capitalize(profile.digital_maturity ?? "unknown")}
          detail={`${profile.digital_signals.length} signals`}
        />
        <Fact label="Research confidence" value={percent(profile.confidence)} />
      </dl>
      {profile.classification_note && (
        <p className="text-sm text-muted-foreground">{profile.classification_note}</p>
      )}
      {profile.issues.length > 0 && (
        <ul className="space-y-1 text-sm text-amber-800 dark:text-amber-300">
          {profile.issues.map((issue) => (
            <li key={issue.code}>⚠ {issue.message}</li>
          ))}
        </ul>
      )}
      <div className="grid gap-4 sm:grid-cols-2">
        <div>
          <h4 className="flex items-center gap-2 text-sm font-medium">
            Known <StatusBadge status="sourced" />
          </h4>
          {profile.summary_known.length === 0 ? (
            <p className="mt-1 text-sm text-muted-foreground">Nothing confirmed by sources yet.</p>
          ) : (
            <ul className="mt-1 list-disc space-y-1 pl-5 text-sm">
              {profile.summary_known.map((point) => (
                <li key={point.statement}>
                  {point.statement}{" "}
                  <span className="text-xs text-muted-foreground">
                    ({point.evidence.length} {point.evidence.length === 1 ? "source" : "sources"})
                  </span>
                </li>
              ))}
            </ul>
          )}
        </div>
        <div>
          <h4 className="flex items-center gap-2 text-sm font-medium">
            Assumed <StatusBadge status="assumption" />
          </h4>
          {profile.summary_assumed.length === 0 ? (
            <p className="mt-1 text-sm text-muted-foreground">No assumptions.</p>
          ) : (
            <ul className="mt-1 list-disc space-y-1 pl-5 text-sm">
              {profile.summary_assumed.map((point) => (
                <li key={point.statement}>
                  {point.statement}{" "}
                  <span className="text-xs text-muted-foreground">({point.reason})</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
      {profile.digital_signals.length > 0 && (
        <div>
          <h4 className="text-sm font-medium">Digital signals</h4>
          <ul className="mt-1 space-y-1 text-sm">
            {profile.digital_signals.map((signal) => (
              <li key={signal.signal}>
                <span className="text-muted-foreground">
                  {signal.direction === "manual" ? "Manual:" : "Digital:"}
                </span>{" "}
                {signal.signal}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  );
}

function Fact({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="font-medium">
        {value}
        {detail && <span className="ml-1 text-xs font-normal text-muted-foreground">{detail}</span>}
      </dd>
    </div>
  );
}

const capitalize = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

// --- Claims -------------------------------------------------------------------------------------

function ClaimsSection({
  orgId,
  claims,
  loading,
  error,
  reasons,
  needsCount,
  readOnly,
  onChanged,
}: {
  orgId: string;
  claims: Claim[];
  loading: boolean;
  error: string | null;
  reasons: Map<string, string[]>;
  needsCount: number;
  readOnly: boolean;
  onChanged: () => void;
}) {
  const [onlyPending, setOnlyPending] = useState(false);
  const shown = onlyPending ? claims.filter((c) => reasons.has(c.id)) : claims;
  const groups = STATUS_ORDER.map((status) => ({
    status,
    items: shown.filter((c) => c.status === status),
  })).filter((group) => group.items.length > 0);

  return (
    <section className="space-y-4" aria-labelledby="claims-heading">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 id="claims-heading" className="text-sm font-medium">
          Claims ({claims.length})
          {needsCount > 0 && (
            <span className="ml-2 font-normal text-amber-800 dark:text-amber-300">
              {needsCount} need confirmation
            </span>
          )}
        </h3>
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={onlyPending}
            onChange={(e) => setOnlyPending(e.target.checked)}
          />
          Only claims needing confirmation
        </label>
      </div>
      {loading && <p className="text-sm text-muted-foreground">Loading claims...</p>}
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      {!loading && !error && shown.length === 0 && (
        <p className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
          {claims.length === 0
            ? "No claims yet. Run research to collect some."
            : "Nothing to confirm."}
        </p>
      )}
      {groups.map((group) => (
        <div key={group.status} className="space-y-2">
          <h4 className="flex items-center gap-2 text-sm">
            <StatusBadge status={group.status} />
            <span className="text-muted-foreground">{group.items.length}</span>
          </h4>
          <ul className="divide-y rounded-md border">
            {group.items.map((claim) => (
              <ClaimRow
                key={claim.id}
                orgId={orgId}
                claim={claim}
                reasons={reasons.get(claim.id) ?? []}
                readOnly={readOnly}
                onChanged={onChanged}
              />
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}

function ClaimRow({
  orgId,
  claim,
  reasons,
  readOnly,
  onChanged,
}: {
  orgId: string;
  claim: Claim;
  reasons: string[];
  readOnly: boolean;
  onChanged: () => void;
}) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState(claim.claim_text);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reviewed = claim.status === "confirmed" || claim.status === "rejected";

  async function review(body: ClaimReview) {
    setBusy(true);
    setError(null);
    try {
      const updated = await reviewClaim(orgId, claim.id, body);
      queryClient.setQueryData<{ items: Claim[]; total: number }>(
        ["research-claims", orgId],
        (old) =>
          old && { ...old, items: old.items.map((c) => (c.id === updated.id ? updated : c)) },
      );
      setEditing(false);
      onChanged();
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="space-y-2 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0 flex-1 space-y-1">
          <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
            <StatusBadge status={claim.status} />
            <span className="rounded bg-muted px-1.5 py-0.5">{claim.category}</span>
            {claim.confidence !== null && <span>confidence {percent(claim.confidence)}</span>}
            {claim.edited && <span>edited</span>}
            {reviewed && claim.machine_status !== claim.status && (
              <span>was {STATUS[claim.machine_status].label.toLowerCase()}</span>
            )}
          </div>
          {editing ? (
            <textarea
              aria-label="Claim text"
              className={textareaClass}
              value={text}
              maxLength={2000}
              onChange={(e) => setText(e.target.value)}
            />
          ) : (
            <p className={cn("text-sm", claim.status === "rejected" && "line-through opacity-70")}>
              {claim.claim_text}
            </p>
          )}
        </div>
        {!readOnly && (
          <div className="flex flex-wrap gap-1">
            {editing ? (
              <>
                <Button
                  size="sm"
                  disabled={busy || !text.trim()}
                  onClick={() => void review({ claim_text: text.trim() })}
                >
                  Save
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy}
                  onClick={() => {
                    setText(claim.claim_text);
                    setEditing(false);
                  }}
                >
                  Cancel
                </Button>
              </>
            ) : (
              <>
                {claim.status !== "confirmed" && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => void review({ status: "confirmed" })}
                  >
                    Confirm
                  </Button>
                )}
                {claim.status !== "rejected" && (
                  <Button
                    size="sm"
                    variant="outline"
                    disabled={busy}
                    onClick={() => void review({ status: "rejected" })}
                  >
                    Reject
                  </Button>
                )}
                {reviewed && (
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => void review({ status: "reopen" })}
                  >
                    Reopen
                  </Button>
                )}
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => setEditing(true)}>
                  Edit
                </Button>
              </>
            )}
          </div>
        )}
      </div>
      {claim.source_excerpt && (
        <blockquote className="border-l-2 pl-3 text-sm italic text-muted-foreground">
          “{claim.source_excerpt}”
        </blockquote>
      )}
      {claim.source_url && (
        <a
          href={claim.source_url}
          target="_blank"
          rel="noopener noreferrer"
          className="block truncate text-xs text-blue-700 hover:underline dark:text-blue-300"
        >
          {displayUrl(claim.source_url)}
        </a>
      )}
      {reasons.length > 0 && (
        <ul className="space-y-0.5 text-xs text-amber-800 dark:text-amber-300">
          {reasons.map((reason) => (
            <li key={reason}>⚠ {reason}</li>
          ))}
        </ul>
      )}
      {error && (
        <p role="alert" className="text-xs text-red-600">
          {error}
        </p>
      )}
    </li>
  );
}

function displayUrl(url: string) {
  try {
    const parsed = new URL(url);
    return `${parsed.hostname}${parsed.pathname === "/" ? "" : parsed.pathname}`;
  } catch {
    return url;
  }
}

// --- Run history --------------------------------------------------------------------------------

function RunHistory({ orgId }: { orgId: string }) {
  const [open, setOpen] = useState<string | null>(null);
  const runs = useQuery({
    queryKey: ["research-runs", orgId],
    queryFn: () => listResearchRuns(orgId),
  });

  return (
    <section className="space-y-2" aria-labelledby="history-heading">
      <h3 id="history-heading" className="text-sm font-medium">
        Run history
      </h3>
      {runs.isPending && <p className="text-sm text-muted-foreground">Loading...</p>}
      {runs.isError && (
        <p role="alert" className="text-sm text-red-600">
          {messageOf(runs.error)}
        </p>
      )}
      {runs.data?.length === 0 && (
        <p className="text-sm text-muted-foreground">No research runs yet.</p>
      )}
      {runs.data && runs.data.length > 0 && (
        <ul className="divide-y rounded-md border">
          {runs.data.map((run) => (
            <li key={run.id}>
              <button
                type="button"
                className="flex w-full flex-wrap items-center justify-between gap-2 p-3 text-left text-sm hover:bg-muted/50"
                aria-expanded={open === run.id}
                onClick={() => setOpen(open === run.id ? null : run.id)}
              >
                <span>
                  <span className="font-medium">{RUN_LABEL[run.status]}</span>{" "}
                  <span className="text-muted-foreground">{when(run.created_at)}</span>
                </span>
                <span className="text-muted-foreground">
                  {run.pages_fetched}/{run.page_cap} pages · {run.claims_count} claims ·{" "}
                  {run.cost_known ? `$${run.total_cost_usd.toFixed(4)}` : "cost unknown"}
                </span>
              </button>
              {open === run.id && <RunDetail orgId={orgId} runId={run.id} />}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function RunDetail({ orgId, runId }: { orgId: string; runId: string }) {
  const detail = useQuery({
    queryKey: ["research-run", orgId, runId],
    queryFn: () => getResearchRun(orgId, runId),
  });
  if (detail.isPending)
    return <p className="px-3 pb-3 text-sm text-muted-foreground">Loading...</p>;
  if (detail.isError)
    return (
      <p role="alert" className="px-3 pb-3 text-sm text-red-600">
        {messageOf(detail.error)}
      </p>
    );
  const run = detail.data;
  return (
    <div className="space-y-2 px-3 pb-3 text-sm">
      <p className="text-muted-foreground">
        {run.status_message}
        {run.domain &&
          ` Site: ${run.domain}${run.domain_source === "search" ? " (inferred)" : ""}.`}
        {run.claims_merged > 0 && ` ${run.claims_merged} duplicates merged.`}
        {run.claims_demoted > 0 && ` ${run.claims_demoted} demoted (quote not found).`}
        {run.claims_kept_reviewed > 0 && ` ${run.claims_kept_reviewed} kept from your reviews.`}
      </p>
      <ul className="space-y-1">
        {run.pages.map((page) => (
          <li key={page.url} className="flex flex-wrap gap-x-2">
            <span
              className={cn(
                "w-16 shrink-0",
                page.status === "read" ? "text-green-700 dark:text-green-400" : "text-red-600",
              )}
            >
              {page.status}
            </span>
            <span className="min-w-0 flex-1 truncate">{displayUrl(page.url)}</span>
            <span className="text-muted-foreground">
              {page.status === "read" ? `${page.claims} claims` : page.error}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}
