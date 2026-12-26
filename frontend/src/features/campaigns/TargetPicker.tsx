"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ErrorNote, messageOf } from "@/features/builder/ui";
import {
  addTargets,
  cleanCriteria,
  previewTargets,
  type Criteria,
  type TargetsAdded,
} from "@/features/campaigns/campaign-client";
import { useStages } from "@/features/leads/LeadDetail";
import { cn } from "@/lib/utils";

const TEXT_FIELDS = [
  { key: "q", label: "Search", placeholder: "Name or website" },
  { key: "state", label: "State", placeholder: "Bihar" },
  { key: "city", label: "City", placeholder: "Patna" },
  { key: "industry", label: "Industry", placeholder: "education" },
  { key: "source", label: "Source", placeholder: "manual, import, discovery" },
] as const;

/** Picks organizations with the organization list's filters (2C) plus lead stages, shows how many
 * match before adding, and reports how many the consent gate (8A) skipped. */
export function TargetPicker({
  campaignId,
  productKey,
  onAdded,
}: {
  campaignId: string;
  /** Set when the campaign introduces an existing product. */
  productKey?: string | null;
  onAdded: (result: TargetsAdded) => void;
}) {
  const [criteria, setCriteria] = useState<Criteria>({});
  const [debounced, setDebounced] = useState<Criteria>({});
  const stages = useStages();

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(criteria), 300);
    return () => clearTimeout(timer);
  }, [criteria]);

  const empty = Object.keys(cleanCriteria(debounced)).length === 0;
  const preview = useQuery({
    queryKey: ["campaign-preview", campaignId, cleanCriteria(debounced)],
    queryFn: () => previewTargets(campaignId, debounced),
    enabled: !empty,
  });

  const add = useMutation({
    mutationFn: () => addTargets(campaignId, criteria),
    onSuccess: (result) => {
      onAdded(result);
      void preview.refetch();
    },
  });

  const stageFilter = criteria.lead_stages ?? [];
  const toAdd = preview.data ? preview.data.matching - preview.data.already_in_campaign : 0;

  return (
    <div className="space-y-4 rounded-lg border p-4">
      <div className="flex flex-wrap items-end gap-3">
        {TEXT_FIELDS.map((field) => (
          <div key={field.key} className="space-y-1">
            <label htmlFor={`target-${field.key}`} className="text-sm font-medium">
              {field.label}
            </label>
            <Input
              id={`target-${field.key}`}
              className="w-44"
              placeholder={field.placeholder}
              value={criteria[field.key] ?? ""}
              onChange={(event) => setCriteria({ ...criteria, [field.key]: event.target.value })}
            />
          </div>
        ))}
        <div className="space-y-1">
          <label htmlFor="target-min-students" className="text-sm font-medium">
            Minimum students
          </label>
          <Input
            id="target-min-students"
            type="number"
            min={1}
            className="w-44"
            placeholder="201"
            value={criteria.min_students ?? ""}
            onChange={(event) =>
              setCriteria({ ...criteria, min_students: Number(event.target.value) || undefined })
            }
          />
        </div>
      </div>
      <p className="text-xs text-muted-foreground">
        Minimum students leaves out institutes known to be smaller. Those with an unknown number
        stay in, so check them by hand.
      </p>
      <fieldset className="space-y-1">
        <legend className="text-sm font-medium">Lead stages</legend>
        <div className="flex flex-wrap gap-1">
          {(stages.data ?? [])
            .filter((s) => !s.closed)
            // Reached by an approved custom software proposal, which a product campaign has not.
            .filter((s) => !productKey || s.stage !== "solution_prepared")
            .map((s) => {
              const on = stageFilter.includes(s.stage);
              return (
                <button
                  key={s.stage}
                  type="button"
                  aria-pressed={on}
                  onClick={() =>
                    setCriteria({
                      ...criteria,
                      lead_stages: on
                        ? stageFilter.filter((x) => x !== s.stage)
                        : [...stageFilter, s.stage],
                    })
                  }
                  className={cn(
                    "rounded-full border px-2 py-0.5 text-xs",
                    on ? "border-primary bg-accent font-medium" : "text-muted-foreground",
                  )}
                >
                  {s.label}
                </button>
              );
            })}
        </div>
      </fieldset>

      <div className="flex flex-wrap items-center justify-between gap-3 border-t pt-3">
        <div className="text-sm" aria-live="polite">
          {empty ? (
            <span className="text-muted-foreground">Set at least one filter.</span>
          ) : preview.isPending ? (
            <span className="text-muted-foreground">Counting...</span>
          ) : preview.isError ? (
            <ErrorNote error={preview.error} />
          ) : (
            <>
              <span className="font-medium">{preview.data.matching}</span> organizations match
              {preview.data.already_in_campaign > 0 &&
                `, ${preview.data.already_in_campaign} already in this campaign`}
              .
              {preview.data.sample.length > 0 && (
                <span className="block text-xs text-muted-foreground">
                  {preview.data.sample.join(", ")}
                  {preview.data.matching > preview.data.sample.length && ", ..."}
                </span>
              )}
            </>
          )}
        </div>
        <Button
          type="button"
          disabled={empty || add.isPending || toAdd <= 0}
          onClick={() => add.mutate()}
        >
          {add.isPending ? "Adding..." : `Add ${toAdd > 0 ? toAdd : ""} targets`}
        </Button>
      </div>
      {add.isError && (
        <p role="alert" className="text-sm text-red-600">
          {messageOf(add.error)}
        </p>
      )}
      {add.data && (
        <p role="status" className="text-sm">
          Added {add.data.added}: {add.data.eligible} may be contacted, {add.data.skipped} skipped
          by the consent check (see the reasons in the targets table).
        </p>
      )}
    </div>
  );
}
