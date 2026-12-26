"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import {
  getDuplicates,
  listMerges,
  mergeOrganizations,
  revertMerge,
  type MergeRecord,
  type MergeSide,
  type OrganizationDetail,
} from "@/features/organizations/client";
import { cn } from "@/lib/utils";

/** Fields the owner picks a side for. The backend applies the same default when one is left out. */
const MERGE_FIELDS = [
  { key: "name", label: "Name" },
  { key: "industry", label: "Industry" },
  { key: "website", label: "Website" },
  { key: "phone_e164", label: "Phone" },
  { key: "country", label: "Country" },
  { key: "state", label: "State" },
  { key: "city", label: "City" },
  { key: "address", label: "Address" },
  { key: "notes", label: "Notes" },
  { key: "student_strength", label: "Student strength" },
] as const;

type FieldKey = (typeof MERGE_FIELDS)[number]["key"];

const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong.";

const formatDate = (value: string) =>
  new Date(value).toLocaleDateString(undefined, { dateStyle: "medium" });

function defaultChoices(winner: OrganizationDetail, loser: OrganizationDetail) {
  const choices = {} as Record<FieldKey, MergeSide>;
  for (const { key } of MERGE_FIELDS) {
    choices[key] = winner[key] === null && loser[key] !== null ? "loser" : "winner";
  }
  return choices;
}

function useRefreshAfterMerge() {
  const queryClient = useQueryClient();
  return async () => {
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ["organization"] }),
      queryClient.invalidateQueries({ queryKey: ["organizations"] }),
      queryClient.invalidateQueries({ queryKey: ["duplicates"] }),
      queryClient.invalidateQueries({ queryKey: ["merges"] }),
    ]);
  };
}

/** Possible duplicates of an active organization, each with a button to review a merge. */
export function DuplicatesPanel({ org }: { org: OrganizationDetail }) {
  const [reviewing, setReviewing] = useState<OrganizationDetail | null>(null);
  const query = useQuery({
    queryKey: ["duplicates", org.id],
    queryFn: () => getDuplicates(org.id),
  });

  const duplicates = query.data?.duplicates ?? [];

  return (
    <section className="space-y-3 border-t pt-6" aria-labelledby="duplicates-heading">
      <div>
        <h2 id="duplicates-heading" className="text-sm font-medium">
          Possible duplicates
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Nothing is merged automatically. Review a match to combine the two records.
        </p>
      </div>
      {query.isPending && <p className="text-sm text-muted-foreground">Checking...</p>}
      {query.isError && (
        <p role="alert" className="text-sm text-red-600">
          {messageOf(query.error)}
        </p>
      )}
      {query.isSuccess && duplicates.length === 0 && (
        <p className="text-sm text-muted-foreground">No likely duplicates found.</p>
      )}
      {duplicates.length > 0 && (
        <ul className="divide-y rounded-md border">
          {duplicates.map((candidate) => (
            <li
              key={candidate.organization.id}
              className="flex flex-wrap items-center justify-between gap-3 p-3"
            >
              <div className="min-w-0">
                <Link
                  href={`/organizations/${candidate.organization.id}`}
                  className="font-medium hover:underline"
                >
                  {candidate.organization.name}
                </Link>
                <p className="text-xs text-muted-foreground">
                  {[candidate.organization.city, candidate.organization.normalized_domain]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
                <p className="mt-1 text-xs">{candidate.reasons.map((r) => r.message).join(" ")}</p>
              </div>
              <Button
                variant="outline"
                size="sm"
                onClick={() => setReviewing(candidate.organization)}
              >
                Review merge
              </Button>
            </li>
          ))}
        </ul>
      )}
      {reviewing && (
        <MergeDialog current={org} other={reviewing} onClose={() => setReviewing(null)} />
      )}
    </section>
  );
}

/** Side-by-side comparison. The owner picks which record survives and, per field, which value. */
function MergeDialog({
  current,
  other,
  onClose,
}: {
  current: OrganizationDetail;
  other: OrganizationDetail;
  onClose: () => void;
}) {
  const router = useRouter();
  const refresh = useRefreshAfterMerge();
  const [keepCurrent, setKeepCurrent] = useState(true);
  const winner = keepCurrent ? current : other;
  const loser = keepCurrent ? other : current;
  const [choices, setChoices] = useState(() => defaultChoices(current, other));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  function swap() {
    setKeepCurrent((value) => !value);
    setChoices(defaultChoices(loser, winner));
  }

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      const result = await mergeOrganizations(winner.id, loser.id, choices);
      await refresh();
      onClose();
      if (result.winner.id !== current.id) router.push(`/organizations/${result.winner.id}`);
    } catch (err) {
      setError(messageOf(err));
      setBusy(false);
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="merge-heading"
        className="max-h-[90vh] w-full max-w-3xl space-y-5 overflow-y-auto rounded-lg border bg-background p-6 shadow-lg"
      >
        <div className="flex items-start justify-between gap-4">
          <h2 id="merge-heading" className="text-lg font-semibold">
            Merge organizations
          </h2>
          <Button variant="ghost" size="sm" onClick={onClose} disabled={busy}>
            Close
          </Button>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-3 rounded-md bg-muted p-3 text-sm">
          <p>
            Keep <strong>{winner.name}</strong>. <strong>{loser.name}</strong> is marked as merged
            and kept read-only; the merge can be undone later.
          </p>
          <Button variant="outline" size="sm" onClick={swap} disabled={busy}>
            Keep the other one
          </Button>
        </div>

        <table className="w-full table-fixed text-sm">
          <caption className="sr-only">Pick the value to keep for each field</caption>
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th scope="col" className="w-28 py-2 font-medium">
                Field
              </th>
              <th scope="col" className="py-2 font-medium">
                Kept: {winner.name}
              </th>
              <th scope="col" className="py-2 font-medium">
                Merged: {loser.name}
              </th>
            </tr>
          </thead>
          <tbody>
            {MERGE_FIELDS.map(({ key, label }) => {
              const same = winner[key] === loser[key];
              return (
                <tr key={key} className="border-b align-top">
                  <th scope="row" className="py-2 pr-2 text-left font-medium">
                    {label}
                  </th>
                  {(["winner", "loser"] as const).map((side) => {
                    const value = (side === "winner" ? winner : loser)[key];
                    const selected = choices[key] === side;
                    return (
                      <td key={side} className="py-2 pr-2">
                        {same ? (
                          <span className="break-words text-muted-foreground">{value ?? "—"}</span>
                        ) : (
                          <label
                            className={cn(
                              "flex cursor-pointer items-start gap-2 rounded-md p-1",
                              selected && "bg-accent",
                            )}
                          >
                            <input
                              type="radio"
                              name={`field-${key}`}
                              className="mt-1"
                              checked={selected}
                              disabled={busy}
                              onChange={() => setChoices({ ...choices, [key]: side })}
                            />
                            <span className="min-w-0 break-words">
                              {value ?? <span className="text-muted-foreground">(blank)</span>}
                            </span>
                          </label>
                        )}
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>

        <p className="text-sm text-muted-foreground">
          Contacts of {loser.name} move to {winner.name}. A contact with the same email (or phone,
          or name when neither has one) is combined into one. The website domains of both stay
          linked to {winner.name}.
        </p>

        {error && (
          <p role="alert" className="text-sm text-red-600">
            {error}
          </p>
        )}

        <div className="flex justify-end gap-2">
          <Button variant="outline" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={() => void confirm()} disabled={busy}>
            {busy ? "Merging..." : `Merge into ${winner.name}`}
          </Button>
        </div>
      </div>
    </div>
  );
}

function useUndo() {
  const refresh = useRefreshAfterMerge();
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [conflicts, setConflicts] = useState<string[]>([]);

  async function undo(mergeId: string) {
    setBusyId(mergeId);
    setError(null);
    setConflicts([]);
    try {
      const result = await revertMerge(mergeId);
      setConflicts(result.conflicts);
      await refresh();
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setBusyId(null);
    }
  }

  return { undo, busyId, error, conflicts };
}

function UndoNotices({ error, conflicts }: { error: string | null; conflicts: string[] }) {
  return (
    <>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      {conflicts.length > 0 && (
        <div role="status" className="rounded-md border p-3 text-sm">
          <p className="font-medium">Merge undone. Some changes made since were kept:</p>
          <ul className="mt-1 list-disc pl-5 text-muted-foreground">
            {conflicts.map((c) => (
              <li key={c}>{c}</li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}

/** Merges into this organization, newest first, each with an undo button while it is in effect. */
export function MergeHistory({ org }: { org: OrganizationDetail }) {
  const { undo, busyId, error, conflicts } = useUndo();
  const query = useQuery({ queryKey: ["merges", org.id], queryFn: () => listMerges(org.id) });
  const merges = (query.data ?? []).filter((m) => m.winner_id === org.id);

  if (merges.length === 0 && conflicts.length === 0 && !error) return null;

  return (
    <section className="space-y-3 border-t pt-6" aria-labelledby="merge-history-heading">
      <h2 id="merge-history-heading" className="text-sm font-medium">
        Merge history
      </h2>
      <UndoNotices error={error} conflicts={conflicts} />
      <ul className="divide-y rounded-md border">
        {merges.map((merge) => (
          <MergeRow
            key={merge.id}
            merge={merge}
            busy={busyId === merge.id}
            onUndo={() => void undo(merge.id)}
          />
        ))}
      </ul>
    </section>
  );
}

function MergeRow({
  merge,
  busy,
  onUndo,
}: {
  merge: MergeRecord;
  busy: boolean;
  onUndo: () => void;
}) {
  const reverted = merge.reverted_at !== null;
  return (
    <li className="flex flex-wrap items-center justify-between gap-3 p-3 text-sm">
      <div>
        <p className={cn(reverted && "text-muted-foreground line-through")}>
          <Link href={`/organizations/${merge.loser_id}`} className="font-medium hover:underline">
            {merge.loser_name}
          </Link>{" "}
          merged in on {formatDate(merge.created_at)}
        </p>
        <p className="text-xs text-muted-foreground">
          {merge.contacts_moved} contacts moved, {merge.contacts_combined} combined
          {merge.aliases_added.length > 0 && ` · domains kept: ${merge.aliases_added.join(", ")}`}
          {reverted && ` · undone on ${formatDate(merge.reverted_at!)}`}
        </p>
      </div>
      {!reverted && (
        <Button variant="outline" size="sm" onClick={onUndo} disabled={busy}>
          {busy ? "Undoing..." : "Undo merge"}
        </Button>
      )}
    </li>
  );
}

/** Shown on a merged organization: where it went, and a way back. */
export function MergedBanner({ org }: { org: OrganizationDetail }) {
  const { undo, busyId, error, conflicts } = useUndo();
  const query = useQuery({ queryKey: ["merges", org.id], queryFn: () => listMerges(org.id) });
  const merge = query.data?.find((m) => m.loser_id === org.id && m.reverted_at === null);

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border p-3 text-sm">
        <p>
          Merged into{" "}
          <Link href={`/organizations/${org.merged_into_id}`} className="font-medium underline">
            {merge?.winner_name ?? "another organization"}
          </Link>
          {org.merged_at && ` on ${formatDate(org.merged_at)}`}. This record is kept read-only for
          history.
        </p>
        {merge && (
          <Button
            variant="outline"
            size="sm"
            disabled={busyId !== null}
            onClick={() => void undo(merge.id)}
          >
            {busyId ? "Undoing..." : "Undo merge"}
          </Button>
        )}
      </div>
      <UndoNotices error={error} conflicts={conflicts} />
    </div>
  );
}
