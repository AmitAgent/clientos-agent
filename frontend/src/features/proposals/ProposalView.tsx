"use client";

import { Fragment, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { textareaClass } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  editProposal,
  exportUrl,
  listProposals,
  overrideViolation,
  setProposalStatus,
  type Proposal,
  type ProposalSection,
  type ProposalStatus,
  type Violation,
} from "@/features/builder/builder-client";
import {
  Badge,
  Empty,
  ErrorNote,
  Loading,
  messageOf,
  type StageProps,
} from "@/features/builder/ui";
import { cn } from "@/lib/utils";

const STATUS_TONE: Record<ProposalStatus, "muted" | "green" | "blue" | "red"> = {
  draft: "muted",
  approved: "green",
  sent: "blue",
  archived: "red",
};

const RULE_LABEL: Record<string, string> = {
  guaranteed_outcome: "Guaranteed outcome",
  employee_replacement: "Replaces staff",
  unlabelled_figure: "Figure without assumption",
  unverified_fact: "Unconfirmed stated as fact",
  pressure_language: "Pressure language",
  missing_section: "Missing section",
  unsupported_claim: "Unsupported claim",
};

/** The proposal stage: the current proposal for review, and earlier versions. */
export function ProposalStage({ orgId, readOnly, onChanged }: StageProps) {
  const query = useQuery({
    queryKey: ["builder-proposals", orgId],
    queryFn: () => listProposals(orgId),
  });
  const [selectedId, setSelectedId] = useState<string | null>(null);

  if (query.isPending) return <Loading label="Loading proposals" />;
  if (query.isError) return <ErrorNote error={query.error} />;
  if (query.data.length === 0) return <Empty>No proposal yet.</Empty>;

  const current = query.data.find((p) => p.is_current) ?? query.data[0];
  const shown = query.data.find((p) => p.id === selectedId) ?? current;

  return (
    <div className="space-y-4">
      {query.data.length > 1 && (
        <label className="flex items-center gap-2 text-sm">
          <span className="text-muted-foreground">Version</span>
          <select
            className="h-8 rounded-md border bg-background px-2"
            value={shown.id}
            onChange={(event) => setSelectedId(event.target.value)}
          >
            {query.data.map((p) => (
              <option key={p.id} value={p.id}>
                v{p.version} · {p.status}
                {p.edited ? " · edited" : ""}
                {p.is_current ? " (current)" : ""}
              </option>
            ))}
          </select>
        </label>
      )}
      <ProposalView
        key={shown.id}
        proposal={shown}
        readOnly={readOnly || !shown.is_current}
        onChanged={(next) => {
          setSelectedId(next?.id ?? null);
          onChanged();
        }}
      />
    </div>
  );
}

/** One proposal: lint results inline, editing (drafts only), overrides, approval and export. */
export function ProposalView({
  proposal,
  readOnly,
  onChanged,
}: {
  proposal: Proposal;
  readOnly: boolean;
  onChanged: (next?: Proposal) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [view, setView] = useState<"full" | "one_page">("full");

  async function act(action: () => Promise<Proposal>) {
    setBusy(true);
    setError(null);
    try {
      const next = await action();
      onChanged(next);
      return next;
    } catch (err) {
      setError(messageOf(err));
      return null;
    } finally {
      setBusy(false);
    }
  }

  const lint = proposal.lint;
  const blocking = lint.violations.filter((v) => !v.overridden);
  const draft = proposal.status === "draft";
  const sections = view === "full" ? proposal.sections : proposal.one_page;

  return (
    <article className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3 className="flex flex-wrap items-center gap-2 text-lg font-semibold">
            {proposal.title}
            <Badge tone={STATUS_TONE[proposal.status]}>{proposal.status}</Badge>
            <Badge tone="muted">v{proposal.version}</Badge>
            {proposal.language === "hi" && <Badge tone="muted">Hindi</Badge>}
          </h3>
          <p className="text-xs text-muted-foreground">
            Created {new Date(proposal.created_at).toLocaleString()}
            {proposal.approved_at &&
              ` · approved ${new Date(proposal.approved_at).toLocaleString()}`}
            {proposal.sent_at && ` · sent ${new Date(proposal.sent_at).toLocaleString()}`}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <a
            className="inline-flex h-8 items-center rounded-md border px-3 text-sm hover:bg-accent"
            href={exportUrl(proposal.id, "pdf")}
          >
            Download PDF
          </a>
          <a
            className="inline-flex h-8 items-center rounded-md border px-3 text-sm hover:bg-accent"
            href={exportUrl(proposal.id, "html")}
            target="_blank"
            rel="noreferrer"
          >
            Open HTML
          </a>
        </div>
      </div>

      <LintSummary proposal={proposal} />

      {!readOnly && (
        <div className="flex flex-wrap gap-2">
          {draft && !editing && (
            <>
              <Button
                size="sm"
                disabled={busy || blocking.length > 0}
                title={
                  blocking.length > 0
                    ? "Fix or override every guardrail finding before approving."
                    : undefined
                }
                onClick={() => void act(() => setProposalStatus(proposal.id, "approved"))}
              >
                Approve
              </Button>
              <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
                Edit
              </Button>
            </>
          )}
          {proposal.status === "approved" && (
            <>
              <Button
                size="sm"
                disabled={busy}
                onClick={() => void act(() => setProposalStatus(proposal.id, "sent"))}
              >
                Mark as sent
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => void act(() => setProposalStatus(proposal.id, "draft"))}
              >
                Back to draft
              </Button>
            </>
          )}
          {proposal.status === "archived" ? (
            <Button
              size="sm"
              variant="outline"
              disabled={busy}
              onClick={() => void act(() => setProposalStatus(proposal.id, "draft"))}
            >
              Restore as draft
            </Button>
          ) : (
            <Button
              size="sm"
              variant="ghost"
              disabled={busy}
              onClick={() => void act(() => setProposalStatus(proposal.id, "archived"))}
            >
              Archive
            </Button>
          )}
        </div>
      )}
      {draft && blocking.length > 0 && !readOnly && (
        <p className="text-sm text-muted-foreground">
          Approval is blocked by {blocking.length} guardrail finding
          {blocking.length === 1 ? "" : "s"}. Edit the text, or keep a passage with a reason.
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}

      {editing ? (
        <ProposalEditor
          proposal={proposal}
          busy={busy}
          onCancel={() => setEditing(false)}
          onSave={async (body) => {
            const next = await act(() => editProposal(proposal.id, body));
            if (next) setEditing(false);
          }}
        />
      ) : (
        <>
          <div role="tablist" className="flex gap-1 border-b text-sm">
            {(["full", "one_page"] as const).map((v) => (
              <button
                key={v}
                type="button"
                role="tab"
                aria-selected={view === v}
                onClick={() => setView(v)}
                className={cn(
                  "border-b-2 px-3 py-1.5",
                  view === v
                    ? "border-primary font-medium"
                    : "border-transparent text-muted-foreground",
                )}
              >
                {v === "full" ? "Full proposal" : "One-page summary"}
              </button>
            ))}
          </div>
          <div className="space-y-5 rounded-lg border p-5">
            {sections.map((section) => (
              <SectionView
                key={section.key}
                section={section}
                violations={lint.violations.filter(
                  (v) => v.section === section.key && v.rule !== "missing_section",
                )}
                proposal={proposal}
                readOnly={readOnly || !draft}
                onChanged={onChanged}
              />
            ))}
          </div>
        </>
      )}
    </article>
  );
}

function LintSummary({ proposal }: { proposal: Proposal }) {
  const { lint } = proposal;
  const missing = lint.violations.filter((v) => v.rule === "missing_section");
  return (
    <div
      className={cn(
        "rounded-md border p-3 text-sm",
        lint.passed
          ? "border-green-300 bg-green-50 text-green-900 dark:bg-green-950 dark:text-green-200"
          : "border-amber-300 bg-amber-50 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
      )}
    >
      <p className="font-medium">
        {lint.passed
          ? "Guardrails passed"
          : `${lint.blocking} guardrail finding${lint.blocking === 1 ? "" : "s"} to resolve`}
        {lint.violations.some((v) => v.overridden) &&
          ` · ${lint.violations.filter((v) => v.overridden).length} kept with a reason`}
      </p>
      <p className="text-xs opacity-80">
        Rules{lint.judge ? " and a model review" : ""} checked{" "}
        {lint.checked_at ? new Date(lint.checked_at).toLocaleString() : "–"}.
      </p>
      {missing.length > 0 && (
        <p className="mt-1">Missing sections: {missing.map((v) => v.section).join(", ")}.</p>
      )}
    </div>
  );
}

/** A section body with each guardrail finding highlighted where it occurs. */
function SectionView({
  section,
  violations,
  proposal,
  readOnly,
  onChanged,
}: {
  section: ProposalSection;
  violations: Violation[];
  proposal: Proposal;
  readOnly: boolean;
  onChanged: (next?: Proposal) => void;
}) {
  const spans = [...violations]
    .filter((v) => v.end > v.start)
    .sort((a, b) => a.start - b.start || b.end - a.end);
  const parts: { text: string; violation?: Violation }[] = [];
  let cursor = 0;
  for (const v of spans) {
    if (v.start < cursor) continue; // overlapping finding: listed below, not highlighted twice
    if (v.start > cursor) parts.push({ text: section.body.slice(cursor, v.start) });
    parts.push({ text: section.body.slice(v.start, v.end), violation: v });
    cursor = v.end;
  }
  if (cursor < section.body.length) parts.push({ text: section.body.slice(cursor) });

  return (
    <section className="space-y-2">
      <h4 className="font-medium">{section.title}</h4>
      <p className="whitespace-pre-wrap text-sm leading-relaxed">
        {parts.map((part, index) =>
          part.violation ? (
            <mark
              key={index}
              title={part.violation.message}
              className={cn(
                "rounded px-0.5",
                part.violation.overridden
                  ? "bg-muted text-foreground"
                  : "bg-amber-200 text-amber-950 dark:bg-amber-800 dark:text-amber-50",
              )}
            >
              {part.text}
            </mark>
          ) : (
            <Fragment key={index}>{part.text}</Fragment>
          ),
        )}
      </p>
      {violations.length > 0 && (
        <ul className="space-y-2">
          {violations.map((v, index) => (
            <ViolationItem
              key={`${v.rule}-${v.start}-${index}`}
              violation={v}
              proposal={proposal}
              readOnly={readOnly}
              onChanged={onChanged}
            />
          ))}
        </ul>
      )}
    </section>
  );
}

function ViolationItem({
  violation: v,
  proposal,
  readOnly,
  onChanged,
}: {
  violation: Violation;
  proposal: Proposal;
  readOnly: boolean;
  onChanged: (next?: Proposal) => void;
}) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function keep() {
    setBusy(true);
    setError(null);
    try {
      const next = await overrideViolation(proposal.id, {
        rule: v.rule,
        excerpt: v.excerpt,
        section: v.section,
        reason,
      });
      setOpen(false);
      onChanged(next);
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="rounded-md border p-2 text-xs">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={v.overridden ? "muted" : "amber"}>{RULE_LABEL[v.rule] ?? v.rule}</Badge>
        {v.source === "judge" && <Badge tone="violet">model review</Badge>}
        <span className="text-muted-foreground">“{v.excerpt}”</span>
      </div>
      <p className="mt-1">{v.message}</p>
      {v.overridden ? (
        <p className="mt-1 text-muted-foreground">Kept by you: {v.override_reason}</p>
      ) : (
        !readOnly &&
        (open ? (
          <form
            className="mt-2 flex flex-wrap items-center gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              void keep();
            }}
          >
            <Input
              aria-label="Reason for keeping this text"
              className="h-8 min-w-[16rem] flex-1"
              placeholder="Why this text is acceptable (at least 10 characters)"
              value={reason}
              onChange={(event) => setReason(event.target.value)}
            />
            <Button size="sm" type="submit" disabled={busy || reason.trim().length < 10}>
              Keep with reason
            </Button>
            <Button size="sm" type="button" variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </form>
        ) : (
          <Button size="sm" variant="ghost" className="mt-1 h-7" onClick={() => setOpen(true)}>
            Keep this text…
          </Button>
        ))
      )}
      {error && (
        <p role="alert" className="mt-1 text-red-600">
          {error}
        </p>
      )}
    </li>
  );
}

function ProposalEditor({
  proposal,
  busy,
  onSave,
  onCancel,
}: {
  proposal: Proposal;
  busy: boolean;
  onSave: (body: {
    title: string;
    sections: ProposalSection[];
    one_page: ProposalSection[];
  }) => Promise<void>;
  onCancel: () => void;
}) {
  const [title, setTitle] = useState(proposal.title);
  const [sections, setSections] = useState(proposal.sections);
  const [onePage, setOnePage] = useState(proposal.one_page);

  const editor = (
    items: ProposalSection[],
    setItems: (next: ProposalSection[]) => void,
    prefix: string,
  ) =>
    items.map((section, index) => (
      <div key={`${prefix}-${section.key}`} className="space-y-1">
        <label htmlFor={`${prefix}-${section.key}`} className="text-sm font-medium">
          {section.title}
        </label>
        <textarea
          id={`${prefix}-${section.key}`}
          className={textareaClass}
          rows={Math.min(14, Math.max(3, section.body.split("\n").length + 1))}
          value={section.body}
          onChange={(event) => {
            const next = [...items];
            next[index] = { ...section, body: event.target.value };
            setItems(next);
          }}
        />
      </div>
    ));

  return (
    <form
      className="space-y-4 rounded-lg border p-4"
      onSubmit={(event) => {
        event.preventDefault();
        void onSave({ title, sections, one_page: onePage });
      }}
    >
      <div className="space-y-1">
        <label htmlFor="proposal-title" className="text-sm font-medium">
          Title
        </label>
        <Input id="proposal-title" value={title} onChange={(e) => setTitle(e.target.value)} />
      </div>
      {editor(sections, setSections, "section")}
      <h4 className="border-t pt-3 text-sm font-medium">One-page summary</h4>
      {editor(onePage, setOnePage, "one-page")}
      <p className="text-xs text-muted-foreground">
        Saving creates a new version and runs the guardrail rules again.
      </p>
      <div className="flex gap-2">
        <Button size="sm" type="submit" disabled={busy}>
          Save new version
        </Button>
        <Button size="sm" type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}
