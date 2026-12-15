"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { textareaClass } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { ErrorNote, Loading, messageOf } from "@/features/builder/ui";
import {
  approveDraft,
  draftDecisions,
  draftHistory,
  editDraft,
  finishTask,
  getDraft,
  queueDraft,
  rejectDraft,
  type AssistedTask,
  type Draft,
  type QueueResult,
} from "@/features/campaigns/campaign-client";
import { DraftStatusBadge, label, useCampaignRefresh } from "@/features/campaigns/ui";
import { useCan } from "@/lib/permissions";
import { cn } from "@/lib/utils";

const EDITABLE = new Set(["draft", "pending_approval", "approved", "rejected"]);

/** One draft (8F): the message as it will be sent, the linter's findings, edit, approve, reject,
 * send now (8G), earlier versions and every send decision. */
export function DraftPanel({
  draftId,
  onClose,
  onReplaced,
}: {
  draftId: string;
  onClose: () => void;
  /** An edit makes a new version with a new id. */
  onReplaced: (id: string) => void;
}) {
  const draft = useQuery({ queryKey: ["draft", draftId], queryFn: () => getDraft(draftId) });

  return (
    <div className="fixed inset-0 z-40 flex justify-end bg-black/30" onClick={onClose}>
      <aside
        role="dialog"
        aria-label="Draft"
        className="h-full w-full max-w-2xl overflow-y-auto bg-background p-5 shadow-xl"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="mb-4 flex items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold">
              {draft.data ? draft.data.organization_name : "Draft"}
            </h2>
            {draft.data && (
              <p className="text-xs text-muted-foreground">
                {label(draft.data.kind)} · {draft.data.channel} · version {draft.data.version}
                {draft.data.edited && " · edited by you"}
              </p>
            )}
          </div>
          <button type="button" aria-label="Close" onClick={onClose}>
            <X className="size-5" />
          </button>
        </div>
        {draft.isPending ? (
          <Loading label="Loading draft" />
        ) : draft.isError ? (
          <ErrorNote error={draft.error} />
        ) : (
          <DraftBody key={draft.data.id} draft={draft.data} onReplaced={onReplaced} />
        )}
      </aside>
    </div>
  );
}

function DraftBody({ draft, onReplaced }: { draft: Draft; onReplaced: (id: string) => void }) {
  const refresh = useCampaignRefresh();
  const [subject, setSubject] = useState(draft.subject ?? "");
  const [body, setBody] = useState(draft.body);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [sent, setSent] = useState<QueueResult | null>(null);

  useEffect(() => {
    setSubject(draft.subject ?? "");
    setBody(draft.body);
  }, [draft.subject, draft.body]);

  const changed =
    body !== draft.body || (draft.channel === "email" && subject !== (draft.subject ?? ""));
  const canEdit = useCan("outreach.edit");
  const canApprove = useCan("outreach.approve");
  const editable = canEdit && draft.is_current && EDITABLE.has(draft.status);
  const violations = draft.lint.violations ?? [];
  const over = body.length > draft.max_chars;

  const act = useMutation({
    mutationFn: async (action: "save" | "approve" | "reject" | "send") => {
      if (action === "save")
        return editDraft(draft.id, {
          subject: draft.channel === "email" ? subject : null,
          body,
        });
      if (action === "approve") return approveDraft(draft.id);
      if (action === "reject") return rejectDraft(draft.id, reason);
      const result = await queueDraft(draft.id);
      setSent(result);
      return result.draft;
    },
    onSuccess: async (next, action) => {
      if (action === "reject") setRejecting(false);
      if (action !== "send") setSent(null);
      await refresh();
      if (next.id !== draft.id) onReplaced(next.id);
      return next;
    },
  });

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-2">
        <DraftStatusBadge status={draft.status} />
        {!draft.is_current && (
          <span className="text-xs text-muted-foreground">A newer version exists.</span>
        )}
        {draft.rejection_reason && (
          <span className="text-xs text-muted-foreground">Rejected: {draft.rejection_reason}</span>
        )}
        {draft.approved_at && (
          <span className="text-xs text-muted-foreground">
            Approved {new Date(draft.approved_at).toLocaleString()}
          </span>
        )}
      </div>

      {draft.channel === "email" && (
        <div className="space-y-1">
          <label htmlFor="draft-subject" className="text-sm font-medium">
            Subject
          </label>
          <Input
            id="draft-subject"
            value={subject}
            readOnly={!editable}
            onChange={(e) => setSubject(e.target.value)}
          />
        </div>
      )}
      <div className="space-y-1">
        <div className="flex items-baseline justify-between">
          <label htmlFor="draft-body" className="text-sm font-medium">
            Message
          </label>
          <span className={cn("text-xs", over ? "text-red-600" : "text-muted-foreground")}>
            {body.length} / {draft.max_chars} characters
          </span>
        </div>
        <textarea
          id="draft-body"
          className={cn(textareaClass, "min-h-[320px] font-mono text-[13px] leading-relaxed")}
          value={body}
          readOnly={!editable}
          onChange={(e) => setBody(e.target.value)}
        />
        {editable && draft.status === "approved" && changed && (
          <p className="text-xs text-amber-700">
            Saving an edit makes a new version that needs approval again.
          </p>
        )}
      </div>

      <section className="space-y-2">
        <h3 className="text-sm font-medium">Checks</h3>
        {violations.length === 0 ? (
          <p className="text-sm text-green-700">The message passed every guardrail.</p>
        ) : (
          <ul className="space-y-1 text-sm">
            {violations.map((v, i) => (
              <li
                key={i}
                className="rounded-md border border-red-200 bg-red-50 p-2 text-red-900 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
              >
                <span className="font-medium">{label(v.rule)}:</span> {v.message}
                {v.text && <span className="mt-0.5 block text-xs italic">“{v.text}”</span>}
              </li>
            ))}
          </ul>
        )}
        {draft.facts.length > 0 && (
          <details className="text-sm">
            <summary className="cursor-pointer text-muted-foreground">
              Facts used ({draft.facts.length})
            </summary>
            <ul className="mt-1 list-disc pl-5 text-muted-foreground">
              {draft.facts.map((f, i) => (
                <li key={f.id ?? i}>{f.text}</li>
              ))}
            </ul>
          </details>
        )}
      </section>

      {act.isError && (
        <p role="alert" className="text-sm text-red-600">
          {messageOf(act.error)}
        </p>
      )}
      {sent && <SendOutcome result={sent} onTaskClosed={refresh} />}

      {editable && (
        <div className="flex flex-wrap gap-2 border-t pt-4">
          {changed ? (
            <>
              <Button
                type="button"
                disabled={act.isPending || over || !body.trim()}
                onClick={() => act.mutate("save")}
              >
                Save edit
              </Button>
              <Button
                type="button"
                variant="ghost"
                onClick={() => {
                  setSubject(draft.subject ?? "");
                  setBody(draft.body);
                }}
              >
                Discard
              </Button>
            </>
          ) : (
            <>
              {canApprove && draft.status === "pending_approval" && (
                <Button
                  type="button"
                  disabled={act.isPending || violations.length > 0}
                  title={violations.length > 0 ? "Fix the findings first." : undefined}
                  onClick={() => act.mutate("approve")}
                >
                  Approve
                </Button>
              )}
              {canApprove && draft.status === "approved" && (
                <Button type="button" disabled={act.isPending} onClick={() => act.mutate("send")}>
                  Send now
                </Button>
              )}
              {draft.status !== "rejected" && (
                <Button
                  type="button"
                  variant="outline"
                  disabled={act.isPending}
                  onClick={() => setRejecting(true)}
                >
                  Reject
                </Button>
              )}
            </>
          )}
        </div>
      )}
      {rejecting && (
        <div className="space-y-2 rounded-md border p-3">
          <label htmlFor="reject-reason" className="text-sm font-medium">
            Why reject this draft?
          </label>
          <Input
            id="reject-reason"
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            autoFocus
          />
          <div className="flex gap-2">
            <Button
              type="button"
              size="sm"
              disabled={!reason.trim() || act.isPending}
              onClick={() => act.mutate("reject")}
            >
              Reject draft
            </Button>
            <Button type="button" size="sm" variant="ghost" onClick={() => setRejecting(false)}>
              Cancel
            </Button>
          </div>
        </div>
      )}

      <History draft={draft} />
      <Decisions draftId={draft.id} />
    </div>
  );
}

function SendOutcome({
  result,
  onTaskClosed,
}: {
  result: QueueResult;
  onTaskClosed: () => Promise<unknown>;
}) {
  const failed = result.decision.rules.filter((r) => !r.ok);
  const text: Record<QueueResult["outcome"], string> = {
    sent: "Sent.",
    queued:
      "Allowed and queued: the background worker sends it (or it waits until the channel's provider is connected).",
    failed: "The provider refused the message; the draft is approved again so you can retry.",
    denied: "Not sent. The send policy said no:",
    task: "Not sent automatically. Send it yourself:",
  };
  return (
    <div role="status" className="rounded-md border p-3 text-sm">
      <p className="font-medium">{text[result.outcome]}</p>
      {result.task && <TaskCard task={result.task} onClosed={onTaskClosed} />}
      {result.outcome === "denied" && (
        <ul className="mt-1 list-disc pl-5">
          {failed.map((r) => (
            <li key={r.rule}>{r.message}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TaskCard({ task, onClosed }: { task: AssistedTask; onClosed: () => Promise<unknown> }) {
  const canEdit = useCan("outreach.edit");
  const [status, setStatus] = useState(task.status);
  const finish = useMutation({
    mutationFn: (action: "done" | "dismiss") => finishTask(task.id, action),
    onSuccess: async (next) => {
      setStatus(next.status);
      await onClosed();
    },
  });
  return (
    <div className="mt-2 space-y-2">
      <p className="text-muted-foreground">{task.reason}</p>
      {status === "open" && canEdit ? (
        <div className="flex flex-wrap gap-2">
          {task.link && (
            <a
              href={task.link}
              target="_blank"
              rel="noopener noreferrer"
              className="rounded-md bg-green-700 px-3 py-1.5 text-white hover:bg-green-800"
            >
              Open WhatsApp
            </a>
          )}
          <Button size="sm" disabled={finish.isPending} onClick={() => finish.mutate("done")}>
            I sent it
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={finish.isPending}
            onClick={() => finish.mutate("dismiss")}
          >
            Dismiss
          </Button>
        </div>
      ) : status === "open" ? null : (
        <p>{status === "done" ? "Recorded as sent." : "Dismissed; the draft is approved again."}</p>
      )}
      {finish.isError && <ErrorNote error={finish.error} />}
    </div>
  );
}

function History({ draft }: { draft: Draft }) {
  const history = useQuery({
    queryKey: ["draft", draft.id, "history"],
    queryFn: () => draftHistory(draft.id),
    enabled: draft.version > 1,
  });
  if (draft.version <= 1) return null;
  return (
    <details className="text-sm">
      <summary className="cursor-pointer font-medium">Versions</summary>
      {history.isError ? (
        <ErrorNote error={history.error} />
      ) : (
        <ul className="mt-2 space-y-2">
          {(history.data ?? []).map((d) => (
            <li key={d.id} className="rounded-md border p-2">
              <div className="mb-1 flex items-center gap-2 text-xs text-muted-foreground">
                Version {d.version} <DraftStatusBadge status={d.status} />
              </div>
              <pre className="whitespace-pre-wrap font-sans text-xs">{d.body}</pre>
            </li>
          ))}
        </ul>
      )}
    </details>
  );
}

function Decisions({ draftId }: { draftId: string }) {
  const decisions = useQuery({
    queryKey: ["draft", draftId, "decisions"],
    queryFn: () => draftDecisions(draftId),
  });
  if (!decisions.data?.length) return null;
  return (
    <details className="text-sm">
      <summary className="cursor-pointer font-medium">
        Send decisions ({decisions.data.length})
      </summary>
      <ul className="mt-2 space-y-2">
        {decisions.data.map((d) => (
          <li key={d.id} className="rounded-md border p-2">
            <p className="text-xs text-muted-foreground">
              {new Date(d.created_at).toLocaleString()} ·{" "}
              <span className={d.allowed ? "text-green-700" : "text-red-700"}>
                {d.allowed ? "Allowed" : "Denied"}
              </span>
            </p>
            <ul className="mt-1 space-y-0.5 text-xs">
              {d.rules.map((r) => (
                <li key={r.rule}>
                  {r.ok ? "✓" : "✗"} {label(r.rule)}: {r.message}
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </details>
  );
}
