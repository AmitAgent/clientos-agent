"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Empty, ErrorNote, Loading, messageOf } from "@/features/builder/ui";
import {
  TARGET_STATUSES,
  approveDrafts,
  changeStatus,
  generateDrafts,
  getCampaign,
  getJob,
  listTargets,
  recheckTargets,
  removeTarget,
  sendApproved,
  type Campaign,
  type CampaignAction,
  type Target,
  type TargetStatus,
} from "@/features/campaigns/campaign-client";
import { DraftPanel } from "@/features/campaigns/DraftPanel";
import { TargetPicker } from "@/features/campaigns/TargetPicker";
import {
  CHANNEL_LABELS,
  CampaignStatusBadge,
  DraftStatusBadge,
  TargetStatusBadge,
  hours,
  label,
  useCampaignRefresh,
} from "@/features/campaigns/ui";
import { VoiceScriptForm } from "@/features/calls/VoiceScriptForm";
import { useCan } from "@/lib/permissions";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 50;

const ACTIONS: Record<Campaign["status"], { action: CampaignAction; text: string }[]> = {
  draft: [
    { action: "activate", text: "Activate" },
    { action: "archive", text: "Archive" },
  ],
  active: [
    { action: "pause", text: "Pause" },
    { action: "complete", text: "Complete" },
  ],
  paused: [
    { action: "resume", text: "Resume" },
    { action: "complete", text: "Complete" },
    { action: "archive", text: "Archive" },
  ],
  completed: [{ action: "archive", text: "Archive" }],
  archived: [],
};

/** One campaign (8D, 8F): status and controls, counts per target status, the target picker, and
 * the targets table with skip reasons, draft status, review and bulk approval. */
export function CampaignDetail({ id }: { id: string }) {
  const canEdit = useCan("outreach.edit");
  const canApprove = useCan("outreach.approve");
  const router = useRouter();
  const params = useSearchParams();
  const openDraft = params.get("draft");
  const refresh = useCampaignRefresh();

  const [filter, setFilter] = useState<TargetStatus | "">("");
  const [page, setPage] = useState(0);
  const [picking, setPicking] = useState(false);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [notice, setNotice] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);

  useEffect(() => setPage(0), [filter]);

  const campaign = useQuery({ queryKey: ["campaign", id], queryFn: () => getCampaign(id) });
  const job = useQuery({
    queryKey: ["job", jobId],
    queryFn: () => getJob(jobId as string),
    enabled: jobId !== null,
    refetchInterval: (q) =>
      q.state.data && ["succeeded", "failed"].includes(q.state.data.status) ? false : 2000,
  });
  const generating = jobId !== null && !["succeeded", "failed"].includes(job.data?.status ?? "");
  const targets = useQuery({
    queryKey: ["campaign-targets", id, filter, page],
    queryFn: () => listTargets(id, filter, PAGE_SIZE, page * PAGE_SIZE),
    refetchInterval: generating ? 3000 : false,
  });

  useEffect(() => {
    if (!job.data) return;
    if (job.data.status === "succeeded") {
      const r = (job.data.result ?? {}) as {
        drafted?: number;
        failed?: { target_id: string; error: string }[];
      };
      const failed = r.failed ?? [];
      setNotice(
        `Drafting finished: ${r.drafted ?? 0} drafted` +
          (failed.length
            ? `, ${failed.length} failed (${[...new Set(failed.map((f) => f.error))].join("; ")})`
            : "") +
          ".",
      );
      setJobId(null);
      void refresh();
    } else if (job.data.status === "failed") {
      setNotice(`Drafting failed: ${job.data.error ?? "unknown error"}`);
      setJobId(null);
      void refresh();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job.data?.status]);

  const setDraft = (draftId: string | null) => {
    const next = new URLSearchParams(params.toString());
    if (draftId) next.set("draft", draftId);
    else next.delete("draft");
    const text = next.toString();
    router.replace(text ? `/campaigns/${id}?${text}` : `/campaigns/${id}`);
  };

  const status = useMutation({
    mutationFn: (action: CampaignAction) => changeStatus(id, action),
    onSuccess: () => refresh(),
    onError: (error) => setNotice(messageOf(error)),
  });
  const recheck = useMutation({
    mutationFn: () => recheckTargets(id),
    onSuccess: async (r) => {
      setNotice(`Rechecked consent for ${r.checked ?? 0} targets; ${r.changed ?? 0} changed.`);
      await refresh();
    },
    onError: (error) => setNotice(messageOf(error)),
  });
  const generate = useMutation({
    mutationFn: () => generateDrafts(id),
    onSuccess: (started) => {
      setNotice(`Writing drafts for ${started.targets} targets...`);
      setJobId(started.job_id);
    },
    onError: (error) => setNotice(messageOf(error)),
  });
  const approve = useMutation({
    mutationFn: () => approveDrafts([...selected]),
    onSuccess: async (results) => {
      const ok = results.filter((r) => r.ok).length;
      const failed = results.filter((r) => !r.ok);
      setNotice(
        `Approved ${ok}.` +
          (failed.length
            ? ` Not approved: ${failed.length} (${[...new Set(failed.map((f) => f.message ?? f.code))].join("; ")}).`
            : ""),
      );
      setSelected(new Set());
      await refresh();
    },
    onError: (error) => setNotice(messageOf(error)),
  });
  const send = useMutation({
    mutationFn: () => sendApproved(id),
    onSuccess: async (r) => {
      const why = r.results
        .filter((x) => x.outcome === "denied")
        .flatMap((x) => x.decision.rules.filter((rule) => !rule.ok).map((rule) => rule.message));
      setNotice(
        `Sent ${r.sent}, queued ${r.queued}, denied ${r.denied}, failed ${r.failed}.` +
          (why.length ? ` ${[...new Set(why)].join(" ")}` : ""),
      );
      await refresh();
    },
    onError: (error) => setNotice(messageOf(error)),
  });
  const remove = useMutation({
    mutationFn: (targetId: string) => removeTarget(id, targetId),
    onSuccess: () => refresh(),
    onError: (error) => setNotice(messageOf(error)),
  });

  if (campaign.isPending) return <Loading label="Loading campaign" />;
  if (campaign.isError) return <ErrorNote error={campaign.error} />;
  const c = campaign.data;
  const editable = canEdit && ["draft", "active", "paused"].includes(c.status);
  const approvable = (targets.data?.items ?? []).filter(
    (t) => t.draft_id && t.draft_status === "pending_approval",
  );

  return (
    <div className="space-y-6">
      <Link
        href="/campaigns"
        className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:underline"
      >
        <ArrowLeft className="size-4" /> Campaigns
      </Link>

      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-semibold tracking-tight">{c.name}</h1>
            <CampaignStatusBadge status={c.status} />
          </div>
          <p className="text-sm text-muted-foreground">
            {CHANNEL_LABELS[c.channel]}
            {c.language === "hi" ? " in Hindi" : ""}
            {c.product_key === "institute_os" ? " · Institute OS" : ""} · up to {c.daily_cap} a day
            · {hours(c.window_start_hour, c.window_end_hour)} India time
            {c.status === "paused" && c.paused_at
              ? ` · paused ${new Date(c.paused_at).toLocaleString()}`
              : ""}
          </p>
          {c.description && <p className="text-sm">{c.description}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          {(canApprove ? ACTIONS[c.status] : []).map(({ action, text }) => (
            <Button
              key={action}
              type="button"
              variant={action === "activate" || action === "resume" ? "default" : "outline"}
              disabled={status.isPending}
              onClick={() => status.mutate(action)}
            >
              {text}
            </Button>
          ))}
        </div>
      </div>

      {c.channel === "voice" && (
        <VoiceScriptForm campaignId={c.id} script={c.voice_script ?? {}} editable={editable} />
      )}

      {c.status === "paused" && (
        <p
          role="status"
          className="rounded-md border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200"
        >
          {c.pause_reason ?? "This campaign is paused. Nothing is sent until you resume it."}
          {c.pause_reason && " Check deliverability before resuming."}
        </p>
      )}
      {c.complaint_count > 0 && (
        <p role="status" className="text-sm text-red-700">
          {c.complaint_count} {c.complaint_count === 1 ? "person" : "people"} marked this
          campaign&apos;s email as spam. They will not be contacted again.
        </p>
      )}

      <div className="flex flex-wrap gap-1" role="group" aria-label="Target status">
        <CountButton on={filter === ""} onClick={() => setFilter("")}>
          All <span className="text-muted-foreground">{c.total_targets}</span>
        </CountButton>
        {TARGET_STATUSES.map((s) => (
          <CountButton key={s} on={filter === s} onClick={() => setFilter(s)}>
            {label(s)} <span className="text-muted-foreground">{c.counts[s] ?? 0}</span>
          </CountButton>
        ))}
      </div>

      {editable && (
        <div className="flex flex-wrap gap-2">
          <Button type="button" variant="outline" onClick={() => setPicking((p) => !p)}>
            {picking ? "Close target picker" : "Add targets"}
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={recheck.isPending}
            onClick={() => recheck.mutate()}
          >
            Recheck consent
          </Button>
          <Button
            type="button"
            variant="outline"
            disabled={generate.isPending || generating || !c.counts.pending}
            onClick={() => generate.mutate()}
          >
            {generating ? "Writing drafts..." : `Write drafts (${c.counts.pending ?? 0} pending)`}
          </Button>
          {canApprove && (
            <>
              <Button
                type="button"
                variant="outline"
                disabled={approve.isPending || selected.size === 0}
                onClick={() => approve.mutate()}
              >
                Approve selected ({selected.size})
              </Button>
              <Button
                type="button"
                disabled={send.isPending || c.status !== "active" || !c.counts.approved}
                title={c.status !== "active" ? "Activate the campaign to send." : undefined}
                onClick={() => send.mutate()}
              >
                Send approved ({c.counts.approved ?? 0})
              </Button>
            </>
          )}
        </div>
      )}

      {notice && (
        <div
          role="status"
          className="flex items-start justify-between gap-3 rounded-md border p-3 text-sm"
        >
          <span>{notice}</span>
          <button type="button" className="text-xs underline" onClick={() => setNotice(null)}>
            Dismiss
          </button>
        </div>
      )}

      {picking && editable && (
        <TargetPicker
          campaignId={id}
          productKey={c.product_key}
          onAdded={() => {
            void refresh();
          }}
        />
      )}

      {targets.isPending ? (
        <Loading label="Loading targets" />
      ) : targets.isError ? (
        <ErrorNote error={targets.error} />
      ) : targets.data.total === 0 ? (
        <Empty>
          {filter ? "No targets with this status." : "No targets yet. Add some with the picker."}
        </Empty>
      ) : (
        <TargetsTable
          targets={targets.data.items}
          total={targets.data.total}
          page={page}
          onPage={setPage}
          selected={selected}
          approvable={approvable}
          onSelect={(ids, on) =>
            setSelected((current) => {
              const next = new Set(current);
              for (const x of ids) {
                if (on) next.add(x);
                else next.delete(x);
              }
              return next;
            })
          }
          onOpen={setDraft}
          onRemove={editable ? (t) => remove.mutate(t.id) : undefined}
        />
      )}

      {openDraft && (
        <DraftPanel draftId={openDraft} onClose={() => setDraft(null)} onReplaced={setDraft} />
      )}
    </div>
  );
}

function CountButton({
  on,
  onClick,
  children,
}: {
  on: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "rounded-full border px-3 py-0.5 text-xs",
        on ? "border-primary bg-accent font-medium" : "",
      )}
    >
      {children}
    </button>
  );
}

function TargetsTable({
  targets,
  total,
  page,
  onPage,
  selected,
  approvable,
  onSelect,
  onOpen,
  onRemove,
}: {
  targets: Target[];
  total: number;
  page: number;
  onPage: (page: number) => void;
  selected: Set<string>;
  approvable: Target[];
  onSelect: (draftIds: string[], on: boolean) => void;
  onOpen: (draftId: string) => void;
  onRemove?: (target: Target) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const ids = approvable.map((t) => t.draft_id as string);
  const all = ids.length > 0 && ids.every((x) => selected.has(x));
  return (
    <div className="space-y-3">
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <thead className="bg-muted/50 text-left">
            <tr>
              <th className="w-8 px-3 py-2">
                <input
                  type="checkbox"
                  aria-label="Select every draft waiting for approval"
                  checked={all}
                  disabled={ids.length === 0}
                  onChange={(e) => onSelect(ids, e.target.checked)}
                />
              </th>
              <th className="px-3 py-2 font-medium">Organization</th>
              <th className="px-3 py-2 font-medium">Contact</th>
              <th className="px-3 py-2 font-medium">Status</th>
              <th className="px-3 py-2 font-medium">Draft</th>
              <th className="px-3 py-2" />
            </tr>
          </thead>
          <tbody>
            {targets.map((t) => {
              const canApprove = t.draft_id !== null && t.draft_status === "pending_approval";
              return (
                <tr key={t.id} className="border-t align-top">
                  <td className="px-3 py-2">
                    {canApprove && (
                      <input
                        type="checkbox"
                        aria-label={`Select the draft for ${t.organization_name}`}
                        checked={selected.has(t.draft_id as string)}
                        onChange={(e) => onSelect([t.draft_id as string], e.target.checked)}
                      />
                    )}
                  </td>
                  <td className="px-3 py-2">
                    <Link
                      href={`/organizations/${t.organization_id}`}
                      className="font-medium hover:underline"
                    >
                      {t.organization_name}
                    </Link>
                    {t.organization_city && (
                      <span className="block text-xs text-muted-foreground">
                        {t.organization_city}
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    {t.contact_name ?? <span className="text-muted-foreground">No contact</span>}
                    {t.contact_address && (
                      <span className="block text-xs text-muted-foreground">
                        {t.contact_address}
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    <TargetStatusBadge status={t.status} />
                    {t.skip_reason && (
                      <span className="mt-1 block max-w-xs text-xs text-muted-foreground">
                        {t.skip_reason}
                      </span>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    {t.draft_id && t.draft_status ? (
                      <button
                        type="button"
                        className="space-y-1 text-left"
                        onClick={() => onOpen(t.draft_id as string)}
                      >
                        <DraftStatusBadge status={t.draft_status} />
                        <span className="block text-xs underline">Review</span>
                      </button>
                    ) : (
                      <span className="text-xs text-muted-foreground">-</span>
                    )}
                  </td>
                  <td className="px-3 py-2 text-right">
                    {onRemove && (t.status === "pending" || t.status === "skipped") && (
                      <button
                        type="button"
                        className="text-xs text-muted-foreground underline"
                        onClick={() => onRemove(t)}
                      >
                        Remove
                      </button>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {pages > 1 && (
        <div className="flex items-center gap-2 text-sm">
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={page === 0}
            onClick={() => onPage(page - 1)}
          >
            Previous
          </Button>
          <span>
            Page {page + 1} of {pages}
          </span>
          <Button
            type="button"
            size="sm"
            variant="outline"
            disabled={page + 1 >= pages}
            onClick={() => onPage(page + 1)}
          >
            Next
          </Button>
        </div>
      )}
    </div>
  );
}
