"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Bot, PauseCircle, PlayCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { textareaClass } from "@/components/ui/field";
import { Badge, ErrorNote, Loading, messageOf, type Tone } from "@/features/builder/ui";
import { DraftPanel } from "@/features/campaigns/DraftPanel";
import { DraftStatusBadge } from "@/features/campaigns/ui";
import {
  LABELS,
  clearAttention,
  correctLabel,
  getConversation,
  labelText,
  sendReply,
  setPaused,
  type Classification,
  type ConversationDetail,
  type Message,
} from "@/features/communications/conversation-client";
import { pollWhenOffline, useLive } from "@/lib/realtime";
import { cn } from "@/lib/utils";

const STATUS_TONES: Record<string, Tone> = {
  received: "muted",
  queued: "violet",
  sending: "violet",
  sent: "blue",
  delivered: "green",
  read: "green",
  failed: "red",
  bounced: "red",
  complained: "red",
  cancelled: "muted",
};

const LABEL_TONES: Partial<Record<string, Tone>> = {
  interested: "green",
  demo_request: "green",
  pricing_request: "amber",
  custom_dev_request: "amber",
  question: "blue",
  complaint: "red",
  opt_out: "red",
  not_interested: "red",
};

export function MessageStatusBadge({ status }: { status: string }) {
  return <Badge tone={STATUS_TONES[status] ?? "muted"}>{labelText(status)}</Badge>;
}

export function LabelBadge({ label, review }: { label: string; review?: boolean }) {
  return (
    <Badge tone={LABEL_TONES[label] ?? "muted"} title={review ? "Needs review" : undefined}>
      {labelText(label)}
      {review ? " ?" : ""}
    </Badge>
  );
}

export function useConversationRefresh() {
  const client = useQueryClient();
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: ["conversations"] }),
      client.invalidateQueries({ queryKey: ["conversation"] }),
      client.invalidateQueries({ queryKey: ["interventions"] }),
    ]);
}

/** One conversation (11G): every channel's messages with status and labels, the memory, reply
 * drafts to edit, approve and send, the AI pause, and the owner's own reply. */
export function ConversationView({ id, compact = false }: { id: string; compact?: boolean }) {
  const live = useLive();
  const conversation = useQuery({
    queryKey: ["conversation", id],
    queryFn: () => getConversation(id),
    refetchInterval: pollWhenOffline(live, 15000),
  });
  if (conversation.isPending) return <Loading label="Loading conversation" />;
  if (conversation.isError) return <ErrorNote error={conversation.error} />;
  return <ConversationBody conversation={conversation.data} compact={compact} />;
}

function ConversationBody({
  conversation: c,
  compact,
}: {
  conversation: ConversationDetail;
  compact: boolean;
}) {
  const refresh = useConversationRefresh();
  const [openDraft, setOpenDraft] = useState<string | null>(null);
  const [pauseReason, setPauseReason] = useState("");

  const pause = useMutation({
    mutationFn: () => setPaused(c.id, !c.ai_paused, pauseReason),
    onSuccess: async () => {
      setPauseReason("");
      await refresh();
    },
  });
  const handled = useMutation({ mutationFn: () => clearAttention(c.id), onSuccess: refresh });
  const memory = c.memory ?? {};
  const remembered = [
    ["Requirements", memory.requirements ?? []],
    ["Objections", memory.objections ?? []],
    ["Preferences", memory.preferences ?? []],
  ] as const;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <Link
            href={`/organizations/${c.organization_id}?tab=communications`}
            className="text-lg font-semibold hover:underline"
          >
            {c.organization_name}
          </Link>
          <p className="text-sm text-muted-foreground">
            {[c.contact_name, c.contact_email, c.contact_phone].filter(Boolean).join(" · ") ||
              "No contact"}
          </p>
          <div className="mt-1 flex flex-wrap gap-1">
            {c.channels.map((channel) => (
              <Badge key={channel} tone="muted">
                {labelText(channel)}
              </Badge>
            ))}
            {c.lead_stage && <Badge tone="violet">Lead: {labelText(c.lead_stage)}</Badge>}
          </div>
        </div>
        <div className="flex flex-col items-end gap-2">
          {!c.ai_paused && (
            <input
              aria-label="Why pause"
              placeholder="Reason (optional)"
              value={pauseReason}
              onChange={(e) => setPauseReason(e.target.value)}
              className="h-8 w-48 rounded-md border bg-background px-2 text-xs"
            />
          )}
          <Button
            size="sm"
            variant={c.ai_paused ? "default" : "outline"}
            disabled={pause.isPending}
            onClick={() => pause.mutate()}
          >
            {c.ai_paused ? <PlayCircle /> : <PauseCircle />}
            {c.ai_paused ? "Resume AI" : "Pause AI"}
          </Button>
        </div>
      </div>
      {pause.isError && <ErrorNote error={pause.error} />}

      {c.ai_paused && (
        <p className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-100">
          AI paused: {c.ai_paused_reason ?? "no reason given"}. AI drafts will not be sent; your own
          replies still go.
        </p>
      )}
      {c.needs_attention && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-red-300 bg-red-50 p-3 text-sm text-red-900 dark:bg-red-950 dark:text-red-100">
          <span className="flex items-center gap-2">
            <AlertTriangle className="size-4" />
            {c.attention_reason ?? "Needs your attention."}
          </span>
          <Button
            size="sm"
            variant="outline"
            disabled={handled.isPending}
            onClick={() => handled.mutate()}
          >
            Mark as handled
          </Button>
        </div>
      )}

      {!compact && (c.summary || remembered.some(([, items]) => items.length > 0)) && (
        <section className="rounded-md border p-3 text-sm">
          <h3 className="font-medium">What we know</h3>
          {c.summary && <p className="mt-1 text-muted-foreground">{c.summary}</p>}
          <div className="mt-2 grid gap-3 sm:grid-cols-3">
            {remembered.map(([title, items]) =>
              items.length ? (
                <div key={title}>
                  <p className="text-xs font-medium uppercase text-muted-foreground">{title}</p>
                  <ul className="mt-1 list-disc pl-4">
                    {items.map((item) => (
                      <li key={item.text}>{item.text}</li>
                    ))}
                  </ul>
                </div>
              ) : null,
            )}
          </div>
        </section>
      )}

      <ol className="space-y-3" aria-label="Messages">
        {c.messages.map((message) => (
          <MessageItem key={message.id} message={message} onChanged={refresh} />
        ))}
      </ol>

      {c.drafts.length > 0 && (
        <section className="space-y-2">
          <h3 className="text-sm font-medium">Reply drafts</h3>
          {c.drafts.map((draft) => (
            <button
              key={draft.id}
              type="button"
              onClick={() => setOpenDraft(draft.id)}
              className="w-full rounded-md border p-3 text-left text-sm hover:bg-muted/50"
            >
              <div className="mb-1 flex flex-wrap items-center gap-2">
                <DraftStatusBadge status={draft.status} />
                <Badge tone={draft.origin === "human" ? "blue" : "violet"}>
                  {draft.origin === "human" ? "Written by you" : "AI draft"}
                </Badge>
                <span className="text-xs text-muted-foreground">
                  {labelText(draft.channel)} · {new Date(draft.created_at).toLocaleString()}
                </span>
              </div>
              <p className="line-clamp-3 whitespace-pre-line">{draft.body}</p>
              {draft.facts.length > 0 && (
                <p className="mt-1 text-xs text-muted-foreground">
                  Sources: {draft.facts.map((f) => f.text).join("; ")}
                </p>
              )}
              <p className="mt-1 text-xs text-primary">Open to edit, approve and send</p>
            </button>
          ))}
        </section>
      )}

      <ReplyBox conversation={c} onSent={refresh} />

      {openDraft && (
        <DraftPanel
          draftId={openDraft}
          onClose={() => {
            setOpenDraft(null);
            void refresh();
          }}
          onReplaced={setOpenDraft}
        />
      )}
    </div>
  );
}

function MessageItem({ message, onChanged }: { message: Message; onChanged: () => unknown }) {
  const inbound = message.direction === "inbound";
  return (
    <li className={cn("flex", inbound ? "justify-start" : "justify-end")}>
      <div
        className={cn(
          "max-w-[85%] rounded-lg border p-3 text-sm",
          inbound ? "bg-background" : "bg-muted/60",
        )}
      >
        <div className="mb-1 flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <span>{inbound ? "Them" : "Us"}</span>
          <span>·</span>
          <span>{labelText(message.channel)}</span>
          <span>·</span>
          <time dateTime={message.occurred_at}>
            {new Date(message.occurred_at).toLocaleString()}
          </time>
          <MessageStatusBadge status={message.status} />
          {Boolean(message.data?.simulated) && <Badge tone="muted">Simulated</Badge>}
        </div>
        {message.subject && <p className="font-medium">{message.subject}</p>}
        <p className="whitespace-pre-line">{message.body || <em>(no text)</em>}</p>
        {message.error && <p className="mt-1 text-xs text-red-600">{message.error}</p>}
        {message.classification && (
          <ClassificationLine classification={message.classification} onChanged={onChanged} />
        )}
      </div>
    </li>
  );
}

function ClassificationLine({
  classification: k,
  onChanged,
}: {
  classification: Classification;
  onChanged: () => unknown;
}) {
  const [editing, setEditing] = useState(false);
  const correct = useMutation({
    mutationFn: (label: (typeof LABELS)[number]) => correctLabel(k.id, label),
    onSuccess: async () => {
      setEditing(false);
      await onChanged();
    },
  });
  const label = k.corrected_label ?? k.label;
  return (
    <div className="mt-2 flex flex-wrap items-center gap-2 border-t pt-2 text-xs">
      <Bot className="size-3.5 text-muted-foreground" />
      <LabelBadge label={label} review={k.needs_review && !k.corrected_label} />
      <span className="text-muted-foreground">
        {k.corrected_label
          ? "corrected by you"
          : k.source === "rule"
            ? "by rule"
            : k.source === "none"
              ? "not classified"
              : `${Math.round(k.confidence * 100)}% sure`}
      </span>
      {k.objection && <Badge tone="amber">Objection: {labelText(k.objection)}</Badge>}
      {k.evidence && <span className="italic text-muted-foreground">“{k.evidence}”</span>}
      {editing ? (
        <select
          aria-label="Correct label"
          className="h-7 rounded border bg-background px-1"
          defaultValue={label}
          disabled={correct.isPending}
          onChange={(e) => correct.mutate(e.target.value as (typeof LABELS)[number])}
        >
          {LABELS.map((l) => (
            <option key={l} value={l}>
              {labelText(l)}
            </option>
          ))}
        </select>
      ) : (
        <button type="button" className="text-primary underline" onClick={() => setEditing(true)}>
          Correct
        </button>
      )}
      {correct.isError && <span className="text-red-600">{messageOf(correct.error)}</span>}
    </div>
  );
}

function ReplyBox({
  conversation: c,
  onSent,
}: {
  conversation: ConversationDetail;
  onSent: () => unknown;
}) {
  const [body, setBody] = useState("");
  const [result, setResult] = useState<string | null>(null);
  const send = useMutation({
    mutationFn: () => sendReply(c.id, body),
    onSuccess: async (sent) => {
      setBody("");
      const reason = sent?.decision?.reason;
      setResult(
        sent
          ? sent.outcome === "denied"
            ? `Not sent: ${reason}`
            : sent.outcome === "task"
              ? "No opt-in: a task to send it from your phone was created."
              : `Message ${sent.outcome}.`
          : "Saved.",
      );
      await onSent();
    },
  });
  if (!c.contact_id) return null;
  return (
    <section className="space-y-2 border-t pt-4">
      <label htmlFor={`reply-${c.id}`} className="text-sm font-medium">
        Reply yourself
      </label>
      <textarea
        id={`reply-${c.id}`}
        className={cn(textareaClass, "min-h-24")}
        value={body}
        onChange={(e) => setBody(e.target.value)}
        placeholder="Your message goes out through the send policy; the AI pause does not stop it."
      />
      <div className="flex items-center gap-3">
        <Button size="sm" disabled={!body.trim() || send.isPending} onClick={() => send.mutate()}>
          Send
        </Button>
        {result && <span className="text-sm text-muted-foreground">{result}</span>}
      </div>
      {send.isError && <ErrorNote error={send.error} />}
    </section>
  );
}
