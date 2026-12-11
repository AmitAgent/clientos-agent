"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { textareaClass } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  addWorkflow,
  getBlueprint,
  getImpact,
  listAutomation,
  listInefficiencies,
  listOpportunities,
  listWorkflows,
  orderOpportunities,
  reviewOpportunity,
  setImpactOverrides,
  updateWorkflow,
  type Impact,
  type Opportunity,
  type OpportunityStatus,
  type Range,
  type Workflow,
  type WorkflowInput,
  type WorkflowUpdate,
} from "@/features/builder/builder-client";
import {
  AssumptionBadge,
  AssumptionTable,
  Badge,
  CertaintyBadge,
  Empty,
  ErrorNote,
  Loading,
  messageOf,
  range,
  type StageProps,
} from "@/features/builder/ui";
import { ApiRequestError } from "@/features/organizations/client";
import { cn } from "@/lib/utils";

const notFound = (error: unknown) => error instanceof ApiRequestError && error.status === 404;

// --- Workflows (6B, 6C) -------------------------------------------------------------------------

/** Steps as editable text: one step per line, "what happens | who | tool". */
const stepsToText = (steps: Workflow["steps"]) =>
  steps.map((s) => [s.description, s.actor, s.tool].filter(Boolean).join(" | ")).join("\n");

function textToSteps(text: string): WorkflowInput["steps"] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const [description, actor = "", tool = ""] = line.split("|").map((part) => part.trim());
      return { description, actor, tool, manual: true };
    });
}

export function WorkflowsStage({ orgId, readOnly, onChanged }: StageProps) {
  const query = useQuery({
    queryKey: ["builder-workflows", orgId],
    queryFn: () => listWorkflows(orgId),
  });
  const [adding, setAdding] = useState(false);

  if (query.isPending) return <Loading label="Loading workflows" />;
  if (query.isError) return <ErrorNote error={query.error} />;

  const departments = new Map<string, Workflow[]>();
  for (const workflow of query.data) {
    departments.set(workflow.department, [
      ...(departments.get(workflow.department) ?? []),
      workflow,
    ]);
  }

  return (
    <div className="space-y-6">
      {query.data.length === 0 && <Empty>No workflows yet. Run this stage to map them.</Empty>}
      {[...departments.entries()].map(([department, workflows]) => (
        <div key={department} className="space-y-3">
          <h3 className="text-sm font-medium text-muted-foreground">{department}</h3>
          {workflows.map((workflow) => (
            <WorkflowCard
              key={workflow.id}
              orgId={orgId}
              workflow={workflow}
              readOnly={readOnly}
              onChanged={onChanged}
            />
          ))}
        </div>
      ))}
      {!readOnly &&
        (adding ? (
          <WorkflowForm
            onCancel={() => setAdding(false)}
            onSave={async (body) => {
              await addWorkflow(orgId, body);
              setAdding(false);
              onChanged();
            }}
          />
        ) : (
          <Button variant="outline" size="sm" onClick={() => setAdding(true)}>
            Add a workflow the agent missed
          </Button>
        ))}
    </div>
  );
}

function WorkflowCard({
  orgId,
  workflow,
  readOnly,
  onChanged,
}: {
  orgId: string;
  workflow: Workflow;
  readOnly: boolean;
  onChanged: () => void;
}) {
  const [mode, setMode] = useState<"view" | "confirm" | "edit">("view");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(body: WorkflowUpdate) {
    setBusy(true);
    setError(null);
    try {
      await updateWorkflow(orgId, workflow.id, body);
      setMode("view");
      setNote("");
      onChanged();
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  const rejected = workflow.status === "rejected";

  return (
    <article className={cn("space-y-3 rounded-lg border p-4", rejected && "opacity-60")}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h4 className="flex flex-wrap items-center gap-2 font-medium">
            {workflow.name}
            <CertaintyBadge status={workflow.status} basis={workflow.basis} />
            {workflow.source === "owner" && <Badge tone="violet">Added by you</Badge>}
            {workflow.version > 1 && <Badge tone="muted">v{workflow.version}</Badge>}
          </h4>
          {workflow.description && (
            <p className="text-sm text-muted-foreground">{workflow.description}</p>
          )}
        </div>
        {!readOnly && mode === "view" && (
          <div className="flex flex-wrap gap-2">
            {workflow.status !== "confirmed" && !rejected && (
              <Button size="sm" variant="outline" onClick={() => setMode("confirm")}>
                Confirm
              </Button>
            )}
            {!rejected && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => void save({ status: "rejected" })}
              >
                Reject
              </Button>
            )}
            {workflow.status !== "hypothesized" && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => void save({ status: "reopen" })}
              >
                Reopen
              </Button>
            )}
            <Button size="sm" variant="ghost" onClick={() => setMode("edit")}>
              Edit
            </Button>
          </div>
        )}
      </div>

      {mode === "edit" ? (
        <WorkflowForm
          initial={workflow}
          onCancel={() => setMode("view")}
          onSave={async (body) =>
            save({
              department: body.department,
              name: body.name,
              description: body.description,
              steps: body.steps,
            })
          }
        />
      ) : (
        <ol className="space-y-1 text-sm">
          {workflow.steps.map((step) => (
            <li key={step.key} className="flex gap-2">
              <span className="w-6 shrink-0 text-xs text-muted-foreground">{step.key}</span>
              <span>
                {step.description}{" "}
                <span className="text-xs text-muted-foreground">
                  (
                  {[step.actor, step.tool, step.manual ? "by hand" : null]
                    .filter(Boolean)
                    .join(", ")}
                  )
                </span>
              </span>
            </li>
          ))}
        </ol>
      )}

      {workflow.review_note && (
        <p className="text-xs text-muted-foreground">Review note: {workflow.review_note}</p>
      )}
      {workflow.evidence.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Backed by {workflow.evidence.length} research claim
          {workflow.evidence.length === 1 ? "" : "s"}.
        </p>
      )}

      {mode === "confirm" && (
        <form
          className="space-y-2"
          onSubmit={(event) => {
            event.preventDefault();
            void save({ status: "confirmed", note });
          }}
        >
          <label htmlFor={`note-${workflow.id}`} className="text-sm font-medium">
            How was this confirmed? (required)
          </label>
          <Input
            id={`note-${workflow.id}`}
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="For example: the principal, on a phone call on 10 Dec"
            required
          />
          <div className="flex gap-2">
            <Button size="sm" type="submit" disabled={busy || note.trim().length === 0}>
              Confirm workflow
            </Button>
            <Button size="sm" type="button" variant="ghost" onClick={() => setMode("view")}>
              Cancel
            </Button>
          </div>
        </form>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
    </article>
  );
}

function WorkflowForm({
  initial,
  onSave,
  onCancel,
}: {
  initial?: Workflow;
  onSave: (body: WorkflowInput) => Promise<void>;
  onCancel: () => void;
}) {
  const [department, setDepartment] = useState(initial?.department ?? "");
  const [name, setName] = useState(initial?.name ?? "");
  const [description, setDescription] = useState(initial?.description ?? "");
  const [steps, setSteps] = useState(initial ? stepsToText(initial.steps) : "");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const prefix = initial?.id ?? "new";

  async function submit() {
    const parsed = textToSteps(steps);
    if (!department.trim() || !name.trim() || parsed.length === 0) {
      setError("Department, name and at least one step are required.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onSave({
        department,
        name,
        description,
        steps: parsed,
        note: initial ? undefined : note || null,
      });
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="space-y-3 rounded-lg border p-4"
      onSubmit={(event) => {
        event.preventDefault();
        void submit();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1">
          <label htmlFor={`${prefix}-department`} className="text-sm font-medium">
            Department
          </label>
          <Input
            id={`${prefix}-department`}
            value={department}
            onChange={(e) => setDepartment(e.target.value)}
          />
        </div>
        <div className="space-y-1">
          <label htmlFor={`${prefix}-name`} className="text-sm font-medium">
            Name
          </label>
          <Input id={`${prefix}-name`} value={name} onChange={(e) => setName(e.target.value)} />
        </div>
      </div>
      <div className="space-y-1">
        <label htmlFor={`${prefix}-description`} className="text-sm font-medium">
          Description
        </label>
        <Input
          id={`${prefix}-description`}
          value={description}
          onChange={(e) => setDescription(e.target.value)}
        />
      </div>
      <div className="space-y-1">
        <label htmlFor={`${prefix}-steps`} className="text-sm font-medium">
          Steps, one per line: what happens | who | tool
        </label>
        <textarea
          id={`${prefix}-steps`}
          className={textareaClass}
          rows={5}
          value={steps}
          onChange={(e) => setSteps(e.target.value)}
          placeholder="Teacher marks attendance | Teacher | paper register"
        />
      </div>
      {!initial && (
        <div className="space-y-1">
          <label htmlFor={`${prefix}-note`} className="text-sm font-medium">
            How do you know? (optional: with a note it is saved as confirmed)
          </label>
          <Input id={`${prefix}-note`} value={note} onChange={(e) => setNote(e.target.value)} />
        </div>
      )}
      {initial && (
        <p className="text-xs text-muted-foreground">
          Saving creates a new version; the old one is kept.
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <Button size="sm" type="submit" disabled={busy}>
          Save
        </Button>
        <Button size="sm" type="button" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

// --- Inefficiencies (6D) ------------------------------------------------------------------------

const CATEGORY: Record<string, string> = {
  manual_repetition: "Manual repetition",
  bottleneck: "Bottleneck",
  communication_gap: "Communication gap",
  duplicate_data_entry: "Duplicate data entry",
};

export function InefficienciesStage({ orgId }: StageProps) {
  const query = useQuery({
    queryKey: ["builder-inefficiencies", orgId],
    queryFn: () => listInefficiencies(orgId),
  });
  if (query.isPending) return <Loading label="Loading inefficiencies" />;
  if (query.isError) return <ErrorNote error={query.error} />;
  if (query.data.length === 0) return <Empty>No inefficiencies yet.</Empty>;
  return (
    <ol className="space-y-3">
      {query.data.map((finding) => (
        <li key={finding.id} className="space-y-2 rounded-lg border p-4">
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs text-muted-foreground">#{finding.rank}</span>
            <h4 className="font-medium">{finding.title}</h4>
            <Badge tone="muted">{CATEGORY[finding.category] ?? finding.category}</Badge>
            <CertaintyBadge status={finding.workflow_status} basis={finding.basis} />
          </div>
          <p className="text-sm">{finding.description}</p>
          <p className="text-xs text-muted-foreground">
            In {finding.workflow_name ?? "a workflow no longer current"}, steps{" "}
            {finding.step_keys.join(", ")}.
          </p>
          <AssumptionTable items={finding.assumptions} />
        </li>
      ))}
    </ol>
  );
}

// --- Opportunities (6E, 6F) ---------------------------------------------------------------------

const OPPORTUNITY_TONE: Record<OpportunityStatus, "green" | "red" | "muted"> = {
  accepted: "green",
  rejected: "red",
  suggested: "muted",
};

export function OpportunitiesStage({ orgId, readOnly, onChanged }: StageProps) {
  const query = useQuery({
    queryKey: ["builder-opportunities", orgId],
    queryFn: () => listOpportunities(orgId),
  });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function act(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onChanged();
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  if (query.isPending) return <Loading label="Loading opportunities" />;
  if (query.isError) return <ErrorNote error={query.error} />;
  if (query.data.length === 0) return <Empty>No opportunities yet.</Empty>;

  const ids = query.data.map((o) => o.id);
  const move = (index: number, by: number) => {
    const next = [...ids];
    const [item] = next.splice(index, 1);
    next.splice(index + by, 0, item);
    return act(() => orderOpportunities(orgId, next));
  };

  return (
    <div className="space-y-3">
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      <p className="text-sm text-muted-foreground">
        {query.data.filter((o) => o.status === "accepted").length} accepted. Only accepted
        opportunities go into the blueprint.
      </p>
      <ol className="space-y-3">
        {query.data.map((opportunity, index) => (
          <OpportunityCard
            key={opportunity.id}
            opportunity={opportunity}
            position={index + 1}
            readOnly={readOnly}
            busy={busy}
            onReview={(status) => act(() => reviewOpportunity(orgId, opportunity.id, status))}
            onUp={index > 0 ? () => move(index, -1) : undefined}
            onDown={index < ids.length - 1 ? () => move(index, 1) : undefined}
          />
        ))}
      </ol>
    </div>
  );
}

function OpportunityCard({
  opportunity: o,
  position,
  readOnly,
  busy,
  onReview,
  onUp,
  onDown,
}: {
  opportunity: Opportunity;
  position: number;
  readOnly: boolean;
  busy: boolean;
  onReview: (status: OpportunityStatus) => Promise<void>;
  onUp?: () => Promise<void>;
  onDown?: () => Promise<void>;
}) {
  return (
    <li className="space-y-2 rounded-lg border p-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h4 className="flex flex-wrap items-center gap-2 font-medium">
          <span className="text-xs text-muted-foreground">#{position}</span>
          {o.title}
          <Badge tone={OPPORTUNITY_TONE[o.status]}>{o.status}</Badge>
          <Badge tone="muted" title={o.rationale}>
            score {o.score.toFixed(2)}
          </Badge>
          {o.manual_rank !== null && <Badge tone="violet">ordered by you</Badge>}
          <Badge tone="muted">{o.effort} effort</Badge>
        </h4>
        {!readOnly && (
          <div className="flex flex-wrap gap-1">
            {o.status !== "accepted" && (
              <Button size="sm" disabled={busy} onClick={() => void onReview("accepted")}>
                Accept
              </Button>
            )}
            {o.status !== "rejected" && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => void onReview("rejected")}
              >
                Reject
              </Button>
            )}
            {o.status !== "suggested" && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy}
                onClick={() => void onReview("suggested")}
              >
                Undo
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              aria-label="Move up"
              disabled={busy || !onUp}
              onClick={() => void onUp?.()}
            >
              ↑
            </Button>
            <Button
              size="sm"
              variant="ghost"
              aria-label="Move down"
              disabled={busy || !onDown}
              onClick={() => void onDown?.()}
            >
              ↓
            </Button>
          </div>
        )}
      </div>
      <dl className="grid gap-2 text-sm sm:grid-cols-3">
        <div>
          <dt className="text-xs text-muted-foreground">Problem</dt>
          <dd>{o.problem}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Automation</dt>
          <dd>{o.automation}</dd>
        </div>
        <div>
          <dt className="text-xs text-muted-foreground">Value</dt>
          <dd>{o.business_value}</dd>
        </div>
      </dl>
      <details className="text-xs text-muted-foreground">
        <summary className="cursor-pointer">Why this rank</summary>
        <p className="mt-1">{o.rationale}</p>
        <p className="mt-1">
          Can build it, per:{" "}
          {o.capabilities.map((c) => c.citation).join("; ") || "no capability on record"}
        </p>
      </details>
      <AssumptionTable items={o.assumptions} />
    </li>
  );
}

// --- Blueprint (6G) -----------------------------------------------------------------------------

export function BlueprintStage({ orgId }: StageProps) {
  const query = useQuery({
    queryKey: ["builder-blueprint", orgId],
    queryFn: () => getBlueprint(orgId),
    retry: (count, error) => !notFound(error) && count < 1,
  });
  if (query.isPending) return <Loading label="Loading blueprint" />;
  if (query.isError) {
    return notFound(query.error) ? (
      <Empty>No blueprint yet.</Empty>
    ) : (
      <ErrorNote error={query.error} />
    );
  }
  const b = query.data.content;
  return (
    <div className="space-y-5">
      <div>
        <h3 className="flex items-center gap-2 font-semibold">
          {b.title} <Badge tone="muted">v{query.data.version}</Badge>
        </h3>
        <p className="text-sm text-muted-foreground">{b.summary}</p>
      </div>
      <Block title="Modules">
        {b.modules.map((m) => (
          <Item key={m.name} title={m.name} text={m.purpose} />
        ))}
      </Block>
      <Block title="Key screens">
        {b.key_screens.map((s) => (
          <Item
            key={`${s.module}-${s.name}`}
            title={`${s.name} (${s.module})`}
            text={`${s.purpose}${s.users.length ? ` · ${s.users.join(", ")}` : ""}`}
          />
        ))}
      </Block>
      <Block title="Data">
        {b.data_entities.map((d) => (
          <Item key={`${d.module}-${d.name}`} title={d.name} text={d.fields.join(", ")} />
        ))}
      </Block>
      <Block title="User roles">
        {b.user_roles.map((r) => (
          <Item key={r.name} title={r.name} text={r.description} />
        ))}
      </Block>
      {b.integrations.length > 0 && (
        <Block title="Integrations">
          {b.integrations.map((i) => (
            <Item
              key={i.name}
              title={`${i.name}${i.required ? "" : " (optional)"}`}
              text={i.purpose}
            />
          ))}
        </Block>
      )}
      <Block title="Automation triggers">
        {b.automation_triggers.map((t) => (
          <Item
            key={t.name}
            title={`${t.name}${t.human_approval ? " · needs approval" : ""}`}
            text={`When ${t.when}: ${t.action}`}
          />
        ))}
      </Block>
      <Block title="Delivery phases">
        {b.delivery_phases.map((p) => (
          <Item key={p.name} title={p.name} text={`${p.goal} (${p.modules.join(", ")})`} />
        ))}
      </Block>
      <Block title="Risks">
        {b.risks.map((r) => (
          <Item key={r.risk} title={r.risk} text={`Mitigation: ${r.mitigation}`} />
        ))}
      </Block>
      <Block title="Out of scope">
        {b.out_of_scope.map((o) => (
          <Item key={o} title={o} />
        ))}
      </Block>
    </div>
  );
}

function Block({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section>
      <h4 className="mb-1 text-sm font-medium">{title}</h4>
      <ul className="space-y-1 text-sm">{children}</ul>
    </section>
  );
}

function Item({ title, text }: { title: string; text?: string }) {
  return (
    <li>
      <span className="font-medium">{title}</span>
      {text && <span className="text-muted-foreground"> — {text}</span>}
    </li>
  );
}

// --- Automation (6H) ----------------------------------------------------------------------------

export function AutomationStage({ orgId }: StageProps) {
  const query = useQuery({
    queryKey: ["builder-automation", orgId],
    queryFn: () => listAutomation(orgId),
  });
  if (query.isPending) return <Loading label="Loading automation design" />;
  if (query.isError) return <ErrorNote error={query.error} />;
  if (query.data.length === 0) return <Empty>No automation design yet.</Empty>;
  return (
    <div className="space-y-4">
      {query.data.map((a) => (
        <article key={a.id} className="space-y-3 rounded-lg border p-4">
          <div>
            <h4 className="flex flex-wrap items-center gap-2 font-medium">
              {a.name}
              <CertaintyBadge status={a.workflow_status} basis="hypothesis" />
            </h4>
            <p className="text-sm text-muted-foreground">
              Starts when: {a.trigger}. Approved by: {a.approver}.
            </p>
          </div>
          <div className="grid gap-4 md:grid-cols-2">
            <div>
              <h5 className="mb-1 text-xs font-medium uppercase text-muted-foreground">Today</h5>
              <ol className="space-y-1 text-sm">
                {a.current_steps.map((s) => (
                  <li key={s.key} className="flex gap-2">
                    <span className="w-6 shrink-0 text-xs text-muted-foreground">{s.key}</span>
                    <span>
                      {s.description}{" "}
                      <span className="text-xs text-muted-foreground">({s.actor})</span>
                    </span>
                  </li>
                ))}
              </ol>
            </div>
            <div>
              <h5 className="mb-1 text-xs font-medium uppercase text-muted-foreground">Proposed</h5>
              <ol className="space-y-1 text-sm">
                {a.proposed_steps.map((s) => (
                  <li key={s.key} className="flex flex-wrap items-center gap-1">
                    <span className="w-6 shrink-0 text-xs text-muted-foreground">{s.key}</span>
                    <span>{s.description}</span>
                    {s.automated ? (
                      <Badge tone="blue">automated</Badge>
                    ) : (
                      <Badge tone="muted">{s.actor}</Badge>
                    )}
                    {s.human_checkpoint && <Badge tone="violet">human checkpoint</Badge>}
                    {s.new ? (
                      <Badge tone="amber">new step</Badge>
                    ) : (
                      <span className="text-xs text-muted-foreground">
                        replaces {s.maps_to.join(", ")}
                      </span>
                    )}
                  </li>
                ))}
              </ol>
            </div>
          </div>
        </article>
      ))}
    </div>
  );
}

// --- Impact (6I) --------------------------------------------------------------------------------

const INPUTS = ["frequency", "minutes", "people"] as const;

export function ImpactStage({ orgId, readOnly, onChanged }: StageProps) {
  const query = useQuery({
    queryKey: ["builder-impact", orgId],
    queryFn: () => getImpact(orgId),
    retry: (count, error) => !notFound(error) && count < 1,
  });
  if (query.isPending) return <Loading label="Loading estimate" />;
  if (query.isError) {
    return notFound(query.error) ? (
      <Empty>No estimate yet.</Empty>
    ) : (
      <ErrorNote error={query.error} />
    );
  }
  const impact = query.data;
  return (
    <div className="space-y-5">
      <dl className="grid gap-4 sm:grid-cols-3">
        <Stat
          label="Time freed per month"
          value={range(impact.hours_saved, "hours")}
          detail={`most likely about ${Math.round(impact.hours_saved.base)}`}
        />
        <Stat
          label="Build effort"
          value={range(impact.build_effort, "person-days")}
          detail={`most likely about ${Math.round(impact.build_effort.base)}`}
        />
        <PriceBand impact={impact} />
      </dl>
      <p className="text-xs text-muted-foreground">
        Ranges come from the assumptions below. Replace an assumption with a value the client
        confirmed to narrow it. Formulas: docs/ESTIMATION.md.
      </p>
      {impact.workload.map((row) => (
        <WorkloadRow
          key={row.automation_id}
          orgId={orgId}
          impact={impact}
          row={row}
          readOnly={readOnly}
          onChanged={onChanged}
        />
      ))}
      <details className="text-sm">
        <summary className="cursor-pointer font-medium">Build effort breakdown</summary>
        <ul className="mt-2 space-y-1 text-sm">
          {impact.build_effort.items.map((item) => (
            <li key={`${item.kind}-${item.name}`}>
              {item.name} <span className="text-muted-foreground">({item.kind})</span>:{" "}
              {item.person_days
                ? range(item.person_days, "days")
                : item.share
                  ? `+${Math.round(item.share.low * 100)}–${Math.round(item.share.high * 100)}%`
                  : ""}
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}

function Stat({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="rounded-lg border p-3">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="text-lg font-semibold">{value}</dd>
      {detail && <dd className="text-xs text-muted-foreground">{detail}</dd>}
    </div>
  );
}

function PriceBand({ impact }: { impact: Impact }) {
  const band = impact.price_band;
  return (
    <div className="rounded-lg border border-dashed p-3">
      <dt className="flex items-center gap-2 text-xs text-muted-foreground">
        Price band <Badge tone="violet">only you see this</Badge>
      </dt>
      <dd className="text-lg font-semibold">
        {band ? `${band.currency} ${range(band)}` : "Not set"}
      </dd>
      <dd className="text-xs text-muted-foreground">{impact.price_note}</dd>
    </div>
  );
}

function WorkloadRow({
  orgId,
  impact,
  row,
  readOnly,
  onChanged,
}: {
  orgId: string;
  impact: Impact;
  row: Impact["workload"][number];
  readOnly: boolean;
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState(false);
  const [values, setValues] = useState<Record<string, Range>>(() =>
    Object.fromEntries(
      INPUTS.map((k) => [
        k,
        { low: row.inputs[k].low, base: row.inputs[k].base, high: row.inputs[k].high },
      ]),
    ),
  );
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function save(clear = false) {
    setBusy(true);
    setError(null);
    const overrides = { ...impact.overrides };
    if (clear) delete overrides[row.automation_id];
    else overrides[row.automation_id] = values;
    try {
      await setImpactOverrides(orgId, overrides);
      setEditing(false);
      onChanged();
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusy(false);
    }
  }

  const confirmed = row.automation_id in impact.overrides;

  return (
    <article className="space-y-2 rounded-lg border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="flex flex-wrap items-center gap-2 font-medium">
          {row.name}
          <span className="text-sm font-normal text-muted-foreground">
            {range(row.hours_saved_per_month, "hours/month")} ·{" "}
            {Math.round(row.automated_share * 100)}% of steps automated
          </span>
        </h4>
        {!readOnly && !editing && (
          <div className="flex gap-2">
            <Button size="sm" variant="outline" onClick={() => setEditing(true)}>
              Enter confirmed values
            </Button>
            {confirmed && (
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => void save(true)}>
                Back to assumptions
              </Button>
            )}
          </div>
        )}
      </div>
      <table className="w-full text-left text-xs">
        <tbody>
          {INPUTS.map((kind) => {
            const input = row.inputs[kind];
            return (
              <tr key={kind} className="border-t">
                <td className="py-1 pr-2 capitalize">{kind}</td>
                <td className="py-1 pr-2">
                  {editing ? (
                    <span className="flex gap-1">
                      {(["low", "base", "high"] as const).map((part) => (
                        <Input
                          key={part}
                          type="number"
                          min={0}
                          step="any"
                          aria-label={`${kind} ${part}`}
                          className="h-7 w-20"
                          value={values[kind][part]}
                          onChange={(e) =>
                            setValues({
                              ...values,
                              [kind]: { ...values[kind], [part]: Number(e.target.value) },
                            })
                          }
                        />
                      ))}
                    </span>
                  ) : (
                    `${range(input, input.unit)} (likely ${input.base})`
                  )}
                </td>
                <td className="py-1">
                  <AssumptionBadge label={input.label} />
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {editing && (
        <div className="flex gap-2">
          <Button size="sm" disabled={busy} onClick={() => void save()}>
            Save confirmed values
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
            Cancel
          </Button>
        </div>
      )}
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
    </article>
  );
}
