"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { textareaClass } from "@/components/ui/field";
import { Badge, Empty, ErrorNote, Loading, type Tone } from "@/features/builder/ui";
import {
  acknowledge,
  dismissIntervention,
  getIntervention,
  listInterventions,
  OUTCOMES,
  REASON_LABELS,
  rebuildPacket,
  resolveIntervention,
  takeOver,
  type Intervention,
  type InterventionDetail,
  type Outcome,
  type Packet,
} from "@/features/intervention/intervention-client";
import { DemoPanel } from "@/features/intervention/DemoPanel";
import { selectClass, useLeadRefresh, useStages } from "@/features/leads/LeadDetail";
import { pollWhenOffline, useLive } from "@/lib/realtime";
import { cn } from "@/lib/utils";
import { useCan } from "@/lib/permissions";

const URGENCY_TONES: Record<string, Tone> = { high: "red", normal: "amber", low: "muted" };
const STATUS_TONES: Record<string, Tone> = {
  open: "red",
  acknowledged: "amber",
  in_progress: "blue",
  resolved: "green",
  dismissed: "muted",
};
const STATUS_TEXT: Record<string, string> = {
  open: "Open",
  acknowledged: "Seen",
  in_progress: "Taken over",
  resolved: "Resolved",
  dismissed: "Dismissed",
};
const OUTCOME_TEXT: Record<Outcome, string> = {
  handled: "Handled",
  interested: "Interested",
  demo_scheduled: "Demo scheduled",
  not_interested: "Not interested",
  converted: "Converted",
  no_response: "No response",
  other: "Other",
};
const VIEWS = [
  ["active", "Needs you"],
  ["resolved", "Resolved"],
  ["dismissed", "Dismissed"],
] as const;

function useInterventionRefresh() {
  const client = useQueryClient();
  const refreshLead = useLeadRefresh();
  return () =>
    Promise.all([
      ...[
        "interventions",
        "intervention",
        "intervention-counts",
        "conversations",
        "conversation",
      ].map((key) => client.invalidateQueries({ queryKey: [key] })),
      refreshLead(),
    ]);
}

/** Human intervention (12F): every escalation in one queue, most urgent first; the selected one
 * opens with its handover packet and the owner's actions. */
export function InterventionPage() {
  const router = useRouter();
  const params = useSearchParams();
  const selected = params.get("i");
  const [view, setView] = useState<string>("active");
  const live = useLive();
  const list = useQuery({
    queryKey: ["interventions", view],
    queryFn: () => listInterventions(view),
    refetchInterval: pollWhenOffline(live, 20_000),
  });
  const open = (id: string | null) =>
    router.replace(id ? `/intervention?i=${id}` : "/intervention", { scroll: false });

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold">Human intervention</h1>
        <p className="text-sm text-muted-foreground">
          Conversations the AI handed to you: interest, demos, pricing, complaints and questions it
          may not answer.
        </p>
      </div>
      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Show">
        {VIEWS.map(([value, text]) => (
          <Button
            key={value}
            role="tab"
            aria-selected={view === value}
            size="sm"
            variant={view === value ? "default" : "outline"}
            onClick={() => setView(value)}
          >
            {text}
          </Button>
        ))}
      </div>
      <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
        <div className={cn("space-y-2", selected && "hidden lg:block")}>
          {list.isPending && <Loading label="Loading the queue" />}
          {list.isError && <ErrorNote error={list.error} />}
          {list.data?.length === 0 && (
            <Empty>{view === "active" ? "Nothing needs you right now." : "None yet."}</Empty>
          )}
          <ul className="space-y-2">
            {list.data?.map((item) => (
              <QueueItem
                key={item.id}
                item={item}
                active={item.id === selected}
                onOpen={() => open(item.id)}
              />
            ))}
          </ul>
        </div>
        <div className={cn(!selected && "hidden lg:block")}>
          {selected ? (
            <div className="space-y-2">
              <Button size="sm" variant="ghost" className="lg:hidden" onClick={() => open(null)}>
                Back to the queue
              </Button>
              <InterventionView id={selected} />
            </div>
          ) : (
            <Empty>Select an item to see its handover packet.</Empty>
          )}
        </div>
      </div>
    </div>
  );
}

function QueueItem({
  item,
  active,
  onOpen,
}: {
  item: Intervention;
  active: boolean;
  onOpen: () => void;
}) {
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        aria-current={active ? "true" : undefined}
        className={cn(
          "w-full space-y-1 rounded-md border p-3 text-left hover:bg-accent",
          active && "border-primary bg-accent",
        )}
      >
        <span className="flex flex-wrap items-center gap-2">
          <Badge tone={URGENCY_TONES[item.urgency] ?? "muted"}>{item.urgency}</Badge>
          <Badge tone={STATUS_TONES[item.status] ?? "muted"}>{STATUS_TEXT[item.status]}</Badge>
          <span className="text-xs text-muted-foreground">
            {REASON_LABELS[item.reason] ?? item.reason}
            {item.trigger_count > 1 ? ` · ${item.trigger_count} times` : ""}
          </span>
        </span>
        <span className="block font-medium">{item.organization_name ?? item.title}</span>
        <span className="line-clamp-2 block text-sm text-muted-foreground">{item.detail}</span>
        <span className="block text-xs text-muted-foreground">
          {new Date(item.last_triggered_at).toLocaleString()}
        </span>
      </button>
    </li>
  );
}

function InterventionView({ id }: { id: string }) {
  const live = useLive();
  const detail = useQuery({
    queryKey: ["intervention", id],
    queryFn: () => getIntervention(id),
    refetchInterval: pollWhenOffline(live, 20_000),
  });
  if (detail.isPending) return <Loading label="Loading the handover packet" />;
  if (detail.isError) return <ErrorNote error={detail.error} />;
  return <InterventionBody item={detail.data} />;
}

function InterventionBody({ item }: { item: InterventionDetail }) {
  const refresh = useInterventionRefresh();
  const canHandle = useCan("interventions.handle");
  const active = ["open", "acknowledged", "in_progress"].includes(item.status);
  const ack = useMutation({ mutationFn: () => acknowledge(item.id), onSuccess: refresh });
  const take = useMutation({ mutationFn: () => takeOver(item.id), onSuccess: refresh });
  const rebuild = useMutation({ mutationFn: () => rebuildPacket(item.id), onSuccess: refresh });
  const transcript = item.packet?.packet.transcript_link;

  return (
    <article className="space-y-5 rounded-md border p-4" aria-label={item.title}>
      <header className="space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={URGENCY_TONES[item.urgency] ?? "muted"}>{item.urgency} urgency</Badge>
          <Badge tone={STATUS_TONES[item.status] ?? "muted"}>{STATUS_TEXT[item.status]}</Badge>
          {item.ai_paused && <Badge tone="amber">AI paused</Badge>}
          {item.outcome && <Badge tone="green">{OUTCOME_TEXT[item.outcome]}</Badge>}
        </div>
        <h2 className="text-xl font-semibold">
          <Link href={`/organizations/${item.organization_id}`} className="hover:underline">
            {item.organization_name}
          </Link>
          <span className="text-muted-foreground">
            {" "}
            · {REASON_LABELS[item.reason] ?? item.reason}
          </span>
        </h2>
        <p className="text-sm">{item.detail}</p>
        {item.recommended_action && (
          <p className="text-sm">
            <span className="font-medium">Suggested: </span>
            {item.recommended_action}
          </p>
        )}
        {item.resolution_note && (
          <p className="text-sm text-muted-foreground">Note: {item.resolution_note}</p>
        )}
      </header>

      {active && (
        <div className="flex flex-wrap gap-2">
          {canHandle && item.status === "open" && (
            <Button
              size="sm"
              variant="outline"
              disabled={ack.isPending}
              onClick={() => ack.mutate()}
            >
              Acknowledge
            </Button>
          )}
          {canHandle && item.status !== "in_progress" && (
            <Button size="sm" disabled={take.isPending} onClick={() => take.mutate()}>
              Take over (pause the AI)
            </Button>
          )}
          {transcript && (
            <Button size="sm" variant="outline" asChild>
              <Link href={transcript}>Open the conversation</Link>
            </Button>
          )}
        </div>
      )}
      {ack.isError && <ErrorNote error={ack.error} />}
      {take.isError && <ErrorNote error={take.error} />}

      {item.packet ? (
        <PacketView packet={item.packet} />
      ) : (
        <p className="text-sm text-muted-foreground">No handover packet yet.</p>
      )}
      <div className="flex items-center gap-2 text-xs text-muted-foreground">
        {item.packet && (
          <span>
            Packet version {item.packet.version}, built{" "}
            {new Date(item.packet.created_at).toLocaleString()}
          </span>
        )}
        {canHandle && (
          <Button
            size="sm"
            variant="ghost"
            disabled={rebuild.isPending}
            onClick={() => rebuild.mutate()}
          >
            Rebuild
          </Button>
        )}
      </div>
      {rebuild.isError && <ErrorNote error={rebuild.error} />}

      {active && canHandle && (
        <>
          <DemoPanel
            organizationId={item.organization_id}
            interventionId={item.id}
            contacts={item.packet?.packet.contacts ?? []}
            onScheduled={refresh}
          />
          <ResolveForm item={item} onDone={refresh} />
        </>
      )}
    </article>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-1">
      <h3 className="text-sm font-medium">{title}</h3>
      {children}
    </section>
  );
}

function Items({ items }: { items: string[] }) {
  if (!items.length) return <p className="text-sm text-muted-foreground">None recorded.</p>;
  return (
    <ul className="list-disc space-y-0.5 pl-5 text-sm">
      {items.map((text, index) => (
        <li key={index}>{text}</li>
      ))}
    </ul>
  );
}

function PacketView({ packet }: { packet: Packet }) {
  const facts = packet.packet;
  const org = facts.organization;
  return (
    <div className="space-y-4">
      <div className="space-y-1 rounded-md bg-muted p-3">
        <p className="text-sm">{packet.summary}</p>
        {packet.next_action && (
          <p className="text-sm">
            <span className="font-medium">Next: </span>
            {packet.next_action}
          </p>
        )}
        <p className="text-xs text-muted-foreground">
          {packet.execution_id
            ? "Briefing written by the handover agent from the facts below."
            : "No model briefing; the conversation summary is shown."}
        </p>
      </div>
      {facts.trigger.message && (
        <Section
          title={`What they wrote${facts.trigger.channel ? ` (${facts.trigger.channel})` : ""}`}
        >
          <blockquote className="whitespace-pre-wrap border-l-2 pl-3 text-sm">
            {facts.trigger.message}
          </blockquote>
        </Section>
      )}
      <div className="grid gap-4 md:grid-cols-2">
        <Section title="Organization">
          <p className="text-sm">
            {org.name}
            {org.industry ? ` · ${org.industry}` : ""}
            {org.city ? ` · ${org.city}` : ""}
          </p>
          {org.website && (
            <a href={org.website} target="_blank" rel="noreferrer" className="text-sm underline">
              {org.website}
            </a>
          )}
          {facts.lead_stage && (
            <p className="text-xs text-muted-foreground">Lead stage: {facts.lead_stage}</p>
          )}
        </Section>
        <Section title="Contacts">
          {facts.contacts.length === 0 && <p className="text-sm text-muted-foreground">None.</p>}
          <ul className="space-y-1 text-sm">
            {facts.contacts.map((c) => (
              <li key={c.id}>
                <span className="font-medium">{c.name ?? "Unnamed"}</span>
                {c.role ? `, ${c.role}` : ""}
                {c.decision_maker && " (decides)"}
                <span className="block text-xs text-muted-foreground">
                  {[c.email, c.phone].filter(Boolean).join(" · ")}
                </span>
              </li>
            ))}
          </ul>
        </Section>
        <Section title="Requirements">
          <Items items={facts.requirements} />
        </Section>
        <Section title="Objections">
          <Items items={facts.objections} />
        </Section>
      </div>
      {facts.preferences.length > 0 && (
        <Section title="Preferences">
          <Items items={facts.preferences} />
        </Section>
      )}
      {facts.claims_to_confirm.length > 0 && (
        <Section title="Research claims to confirm before relying on them">
          <ul className="space-y-1 text-sm">
            {facts.claims_to_confirm.map((claim) => (
              <li key={claim.id} className="flex flex-wrap items-center gap-2">
                <Badge tone="amber">{claim.status}</Badge>
                {claim.text}
              </li>
            ))}
          </ul>
        </Section>
      )}
      {facts.proposal && (
        <Section title="Approved proposal">
          <details>
            <summary className="cursor-pointer text-sm text-muted-foreground">Show</summary>
            <p className="whitespace-pre-wrap text-sm">{facts.proposal}</p>
          </details>
        </Section>
      )}
      <Section title="Latest messages">
        <ol className="space-y-2">
          {facts.recent_messages.map((m) => (
            <li
              key={m.id}
              className={cn(
                "rounded-md border p-2 text-sm",
                m.direction === "outbound" && "bg-muted",
              )}
            >
              <span className="block text-xs text-muted-foreground">
                {m.direction === "inbound" ? "Them" : "Us"} · {m.channel} ·{" "}
                {new Date(m.at).toLocaleString()}
              </span>
              <span className="whitespace-pre-wrap">{m.body}</span>
            </li>
          ))}
        </ol>
        {facts.transcript_link && (
          <Link href={facts.transcript_link} className="text-sm underline">
            Full transcript
          </Link>
        )}
      </Section>
    </div>
  );
}

function ResolveForm({ item, onDone }: { item: InterventionDetail; onDone: () => unknown }) {
  const stages = useStages();
  const [outcome, setOutcome] = useState<Outcome>("handled");
  const [stage, setStage] = useState("");
  const [note, setNote] = useState("");
  const [resume, setResume] = useState(false);
  const allowed = stages.data?.find((s) => s.stage === item.lead_stage)?.to ?? [];
  const resolve = useMutation({
    mutationFn: () =>
      resolveIntervention(item.id, {
        outcome,
        note: note.trim() || undefined,
        lead_stage: stage || undefined,
        resume_ai: resume,
      }),
    onSuccess: onDone,
  });
  const dismiss = useMutation({
    mutationFn: () => dismissIntervention(item.id, note.trim() || undefined),
    onSuccess: onDone,
  });
  return (
    <form
      className="space-y-3 border-t pt-4"
      onSubmit={(event) => {
        event.preventDefault();
        resolve.mutate();
      }}
    >
      <h3 className="text-sm font-medium">Resolve</h3>
      <div className="flex flex-wrap gap-3">
        <label className="space-y-1 text-sm">
          <span className="block">Outcome</span>
          <select
            className={selectClass}
            value={outcome}
            onChange={(event) => setOutcome(event.target.value as Outcome)}
          >
            {OUTCOMES.map((value) => (
              <option key={value} value={value}>
                {OUTCOME_TEXT[value]}
              </option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-sm">
          <span className="block">Move the lead to</span>
          <select
            className={selectClass}
            value={stage}
            onChange={(event) => setStage(event.target.value)}
          >
            <option value="">Leave it</option>
            {allowed.map((value) => (
              <option key={value} value={value}>
                {stages.data?.find((s) => s.stage === value)?.label ?? value}
              </option>
            ))}
          </select>
        </label>
      </div>
      <label className="block space-y-1 text-sm">
        <span className="block">
          Note (a reason is needed to move a lead to Rejected or Do not contact)
        </span>
        <textarea
          className={textareaClass}
          rows={2}
          value={note}
          onChange={(event) => setNote(event.target.value)}
        />
      </label>
      {item.ai_paused && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={resume} onChange={(e) => setResume(e.target.checked)} />
          Let the AI draft replies in this conversation again
        </label>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" size="sm" disabled={resolve.isPending}>
          Resolve
        </Button>
        <Button
          type="button"
          size="sm"
          variant="outline"
          disabled={dismiss.isPending}
          onClick={() => dismiss.mutate()}
        >
          Dismiss
        </Button>
      </div>
      {resolve.isError && <ErrorNote error={resolve.error} />}
      {dismiss.isError && <ErrorNote error={dismiss.error} />}
    </form>
  );
}
