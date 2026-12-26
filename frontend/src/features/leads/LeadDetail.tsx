"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { ConvertButton } from "@/features/clients/ConvertButton";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { textareaClass } from "@/components/ui/field";
import { Badge, ErrorNote, Loading, type Tone } from "@/features/builder/ui";
import { DemoPanel } from "@/features/intervention/DemoPanel";
import {
  addNote,
  getOwners,
  getStages,
  getTimeline,
  moveLead,
  setOwner,
  type Lead,
  type LeadActivity,
  type LeadStage,
  type StageInfo,
} from "@/features/leads/lead-client";
import { useProduct } from "@/features/organizations/useProduct";

export const selectClass = "h-9 rounded-md border border-input bg-background px-2 text-sm";

export const STAGE_TONES: Record<LeadStage, Tone> = {
  discovered: "muted",
  researched: "blue",
  solution_prepared: "violet",
  contacted: "blue",
  replied: "violet",
  interested: "green",
  human_intervention: "amber",
  demo_scheduled: "green",
  converted: "green",
  rejected: "red",
  do_not_contact: "red",
};

export function StageBadge({ stage, label }: { stage: LeadStage; label: string }) {
  return <Badge tone={STAGE_TONES[stage]}>{label}</Badge>;
}

export function useStages() {
  return useQuery({ queryKey: ["lead-stages"], queryFn: getStages, staleTime: Infinity });
}

export function useOwners() {
  return useQuery({ queryKey: ["lead-owners"], queryFn: getOwners, staleTime: 60_000 });
}

export function labelOf(stages: StageInfo[] | undefined, stage: string | null) {
  return stages?.find((s) => s.stage === stage)?.label ?? stage ?? "";
}

/** Invalidate everything that shows a lead after a change. */
export function useLeadRefresh() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all(
      ["leads", "lead", "lead-timeline", "org-lead"].map((key) =>
        queryClient.invalidateQueries({ queryKey: [key] }),
      ),
    );
}

/** Move form: the allowed next stages only, and a reason where the stage needs one. */
export function MoveForm({ lead, readOnly }: { lead: Lead; readOnly?: boolean }) {
  const stages = useStages();
  const refresh = useLeadRefresh();
  const [target, setTarget] = useState<LeadStage | "">("");
  const [reason, setReason] = useState("");
  const info = stages.data?.find((s) => s.stage === lead.stage);
  const { product } = useProduct(lead.organization_id);
  const needsReason = target !== "" && (info?.reason_required_to.includes(target) ?? false);
  const move = useMutation({
    mutationFn: () => moveLead(lead.id, target as LeadStage, reason.trim() || undefined),
    onSuccess: async () => {
      setTarget("");
      setReason("");
      await refresh();
    },
  });

  if (readOnly || lead.archived_at) return null;
  if (info && info.to.length === 0) {
    return <p className="text-sm text-muted-foreground">{info.label} is final.</p>;
  }
  return (
    <form
      className="space-y-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (target) move.mutate();
      }}
    >
      <div className="flex flex-wrap items-end gap-2">
        <div className="space-y-1">
          <label htmlFor={`move-${lead.id}`} className="text-sm font-medium">
            Move to
          </label>
          <select
            id={`move-${lead.id}`}
            className={selectClass}
            value={target}
            onChange={(event) => setTarget(event.target.value as LeadStage | "")}
          >
            <option value="">Choose a stage</option>
            {(info?.to ?? [])
              // "Solution prepared" means a custom software proposal was approved.
              .filter((stage) => !product || stage !== "solution_prepared")
              .map((stage) => (
                <option key={stage} value={stage}>
                  {labelOf(stages.data, stage)}
                </option>
              ))}
          </select>
        </div>
        <Button type="submit" size="sm" disabled={!target || move.isPending}>
          {move.isPending ? "Moving..." : "Move"}
        </Button>
      </div>
      {needsReason && (
        <div className="space-y-1">
          <label htmlFor={`reason-${lead.id}`} className="text-sm font-medium">
            Reason (required)
          </label>
          <Input
            id={`reason-${lead.id}`}
            value={reason}
            placeholder="For example: asked not to be contacted"
            onChange={(event) => setReason(event.target.value)}
          />
        </div>
      )}
      {move.isError && <ErrorNote error={move.error} />}
    </form>
  );
}

function OwnerSelect({ lead, readOnly }: { lead: Lead; readOnly?: boolean }) {
  const owners = useOwners();
  const refresh = useLeadRefresh();
  const change = useMutation({
    mutationFn: (ownerId: string | null) => setOwner(lead.id, ownerId),
    onSuccess: refresh,
  });
  return (
    <div className="space-y-1">
      <label htmlFor={`owner-${lead.id}`} className="text-sm font-medium">
        Owner
      </label>
      <select
        id={`owner-${lead.id}`}
        className={selectClass}
        value={lead.owner_id ?? ""}
        disabled={readOnly || change.isPending || !!lead.archived_at}
        onChange={(event) => change.mutate(event.target.value || null)}
      >
        <option value="">Unassigned</option>
        {(owners.data ?? []).map((owner) => (
          <option key={owner.id} value={owner.id}>
            {owner.name}
          </option>
        ))}
      </select>
      {change.isError && <ErrorNote error={change.error} />}
    </div>
  );
}

function NoteForm({ lead }: { lead: Lead }) {
  const refresh = useLeadRefresh();
  const [text, setText] = useState("");
  const save = useMutation({
    mutationFn: () => addNote(lead.id, text),
    onSuccess: async () => {
      setText("");
      await refresh();
    },
  });
  return (
    <form
      className="space-y-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (text.trim()) save.mutate();
      }}
    >
      <label htmlFor={`note-${lead.id}`} className="text-sm font-medium">
        Add a note
      </label>
      <textarea
        id={`note-${lead.id}`}
        className={textareaClass}
        rows={2}
        value={text}
        onChange={(event) => setText(event.target.value)}
      />
      <Button type="submit" size="sm" variant="outline" disabled={!text.trim() || save.isPending}>
        Save note
      </Button>
      {save.isError && <ErrorNote error={save.error} />}
    </form>
  );
}

function describe(entry: LeadActivity, stages: StageInfo[] | undefined) {
  switch (entry.kind) {
    case "created":
      return `Lead created at ${labelOf(stages, entry.to_stage)}`;
    case "stage_changed":
      return `${labelOf(stages, entry.from_stage)} → ${labelOf(stages, entry.to_stage)}`;
    case "owner_changed":
      return entry.data.to ? "Owner changed" : "Owner removed";
    case "note":
      return "Note";
    case "merged":
      return entry.reason ? "Organization merge reverted" : "Moved by an organization merge";
    case "archived":
      return "Lead archived";
    case "restored":
      return "Lead restored";
  }
}

export function Timeline({ leadId }: { leadId: string }) {
  const stages = useStages();
  const timeline = useQuery({
    queryKey: ["lead-timeline", leadId],
    queryFn: () => getTimeline(leadId),
  });
  if (timeline.isPending) return <Loading label="Loading timeline" />;
  if (timeline.isError) return <ErrorNote error={timeline.error} />;
  return (
    <ol className="space-y-3 border-l pl-4" aria-label="Lead timeline">
      {timeline.data.map((entry) => {
        const why = typeof entry.data.why === "string" ? entry.data.why : null;
        const reason = entry.reason && entry.kind !== "merged" ? entry.reason : null;
        return (
          <li key={entry.id} className="text-sm">
            <p className="font-medium">{describe(entry, stages.data)}</p>
            {reason && <p className="whitespace-pre-wrap text-muted-foreground">{reason}</p>}
            <p className="text-xs text-muted-foreground">
              {new Date(entry.created_at).toLocaleString()} ·{" "}
              {entry.actor === "system" ? `Automatic${why ? `: ${why}` : ""}` : entry.actor_name}
            </p>
          </li>
        );
      })}
    </ol>
  );
}

/** One lead: stage, owner, move, note and timeline. Used in the drawer and the Lead tab. */
export function LeadDetail({
  lead,
  readOnly,
  showOrganization,
}: {
  lead: Lead;
  readOnly?: boolean;
  showOrganization?: boolean;
}) {
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        {showOrganization && (
          <Link
            href={`/organizations/${lead.organization_id}?tab=lead`}
            className="text-lg font-semibold hover:underline"
          >
            {lead.organization.name}
          </Link>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <StageBadge stage={lead.stage} label={lead.stage_label} />
          {lead.archived_at && <Badge tone="muted">Archived</Badge>}
          <span className="text-xs text-muted-foreground">
            since {new Date(lead.stage_changed_at).toLocaleDateString()} · source {lead.source}
          </span>
        </div>
        {lead.stage_reason && (
          <p className="text-sm text-muted-foreground">Reason: {lead.stage_reason}</p>
        )}
      </div>
      <div className="flex flex-wrap items-start gap-6">
        <OwnerSelect lead={lead} readOnly={readOnly} />
        {!readOnly && !lead.archived_at && <ConvertButton leadId={lead.id} stage={lead.stage} />}
      </div>
      <MoveForm lead={lead} readOnly={readOnly} />
      {!readOnly && <NoteForm lead={lead} />}
      <DemoPanel organizationId={lead.organization_id} readOnly={readOnly} />
      <div className="space-y-2">
        <h3 className="text-sm font-medium">Timeline</h3>
        <Timeline leadId={lead.id} />
      </div>
    </div>
  );
}
