"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  getDiscoveryRun,
  isActive,
  listDiscoveryRuns,
  startDiscovery,
  type DiscoveryOutcome,
  type DiscoveryRun,
  type SearchArea,
} from "@/features/organizations/discovery-client";
import { cn } from "@/lib/utils";

const MAX_QUANTITY = 100;
const MAX_RADIUS_KM = 50;
const POLL_MS = 1500;

/** Reads "26.0123, 86.2456", the format Google Maps copies. Returns an error message if invalid. */
function parseArea(center: string, radius: string): SearchArea | null | string {
  if (!center.trim() && !radius.trim()) return null;
  const match = /^(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)$/.exec(center.trim());
  if (!match) return "Center must be a latitude and longitude, for example 26.0123, 86.2456.";
  const [latitude, longitude] = [Number(match[1]), Number(match[2])];
  if (Math.abs(latitude) > 85 || Math.abs(longitude) > 180) {
    return "Center is not a valid latitude and longitude.";
  }
  const km = Number(radius);
  if (!radius.trim() || !(km >= 0.5 && km <= MAX_RADIUS_KM)) {
    return `Radius must be from 0.5 to ${MAX_RADIUS_KM} km.`;
  }
  return { latitude, longitude, radius_km: km };
}

const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong.";

const STATUS_LABEL = {
  queued: "Queued",
  running: "Running",
  succeeded: "Done",
  failed: "Failed",
} as const;

const OUTCOME_LABEL = { created: "Added", duplicate: "Duplicate", invalid: "Invalid" } as const;
const OUTCOME_CLASS = {
  created: "text-green-700",
  duplicate: "text-muted-foreground",
  invalid: "text-red-600",
} as const;

export function DiscoverButton() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button variant="outline" onClick={() => setOpen(true)}>
        Discover
      </Button>
      {open && <DiscoveryDialog onClose={() => setOpen(false)} />}
    </>
  );
}

function DiscoveryDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<string | null>(null);
  const runs = useQuery({
    queryKey: ["discovery-runs"],
    queryFn: listDiscoveryRuns,
    refetchInterval: (query) => (query.state.data?.some(isActive) ? POLL_MS : false),
  });

  // Refresh the organizations table once a run that was in progress finishes.
  const wasActive = useRef(new Set<string>());
  useEffect(() => {
    for (const run of runs.data ?? []) {
      if (isActive(run)) wasActive.current.add(run.id);
      else if (wasActive.current.delete(run.id)) {
        void queryClient.invalidateQueries({ queryKey: ["organizations"] });
        void queryClient.invalidateQueries({ queryKey: ["discovery-run", run.id] });
      }
    }
  }, [runs.data, queryClient]);

  const busy = runs.data?.some(isActive) ?? false;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="discovery-heading"
        className="max-h-[90vh] w-full max-w-3xl space-y-6 overflow-y-auto rounded-lg border bg-background p-6 shadow-lg"
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2 id="discovery-heading" className="text-lg font-semibold">
              Discover organizations
            </h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Find organizations that match your criteria. New ones are added; likely duplicates of
              what you already have are skipped.
            </p>
          </div>
          <Button variant="ghost" size="sm" onClick={onClose}>
            Close
          </Button>
        </div>

        <CriteriaForm
          disabled={busy}
          onStarted={(run) => {
            setSelected(run.id);
            void queryClient.invalidateQueries({ queryKey: ["discovery-runs"] });
          }}
        />

        <section className="space-y-2" aria-labelledby="runs-heading">
          <h3 id="runs-heading" className="text-sm font-medium">
            Recent runs
          </h3>
          {runs.isPending && <p className="text-sm text-muted-foreground">Loading...</p>}
          {runs.isError && (
            <p role="alert" className="text-sm text-red-600">
              {messageOf(runs.error)}
            </p>
          )}
          {runs.data?.length === 0 && (
            <p className="text-sm text-muted-foreground">No discovery runs yet.</p>
          )}
          {runs.data && runs.data.length > 0 && (
            <ul className="divide-y rounded-md border">
              {runs.data.map((run) => (
                <RunRow
                  key={run.id}
                  run={run}
                  expanded={selected === run.id}
                  onToggle={() => setSelected(selected === run.id ? null : run.id)}
                />
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}

function CriteriaForm({
  disabled,
  onStarted,
}: {
  disabled: boolean;
  onStarted: (run: DiscoveryRun) => void;
}) {
  const [industry, setIndustry] = useState("");
  const [targetType, setTargetType] = useState("");
  const [location, setLocation] = useState("");
  const [keywords, setKeywords] = useState("");
  const [center, setCenter] = useState("");
  const [radius, setRadius] = useState("");
  const [quantity, setQuantity] = useState("20");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const count = Number(quantity);
    if (!industry.trim() || !location.trim()) {
      setError("Industry and location are required.");
      return;
    }
    if (!Number.isInteger(count) || count < 1 || count > MAX_QUANTITY) {
      setError(`Quantity must be a whole number from 1 to ${MAX_QUANTITY}.`);
      return;
    }
    const area = parseArea(center, radius);
    if (typeof area === "string") {
      setError(area);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const run = await startDiscovery({
        industry: industry.trim(),
        target_type: targetType.trim() || null,
        location: location.trim(),
        keywords: keywords
          .split(",")
          .map((k) => k.trim())
          .filter(Boolean),
        area,
        quantity: count,
      });
      onStarted(run);
    } catch (err) {
      setError(messageOf(err));
    } finally {
      setSubmitting(false);
    }
  }

  const locked = disabled || submitting;

  return (
    <form onSubmit={(e) => void submit(e)} className="space-y-4" aria-label="Discovery criteria">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Industry" htmlFor="discovery-industry">
          <Input
            id="discovery-industry"
            placeholder="Education"
            value={industry}
            maxLength={100}
            onChange={(e) => setIndustry(e.target.value)}
            disabled={locked}
          />
        </Field>
        <Field label="Type of organization (optional)" htmlFor="discovery-type">
          <Input
            id="discovery-type"
            placeholder="private school"
            value={targetType}
            maxLength={100}
            onChange={(e) => setTargetType(e.target.value)}
            disabled={locked}
          />
        </Field>
        <Field label="Location" htmlFor="discovery-location">
          <Input
            id="discovery-location"
            placeholder="Patna, Bihar, India"
            value={location}
            maxLength={200}
            onChange={(e) => setLocation(e.target.value)}
            disabled={locked}
          />
        </Field>
        <Field label="Keywords (optional, comma separated)" htmlFor="discovery-keywords">
          <Input
            id="discovery-keywords"
            placeholder="CBSE, English medium"
            value={keywords}
            onChange={(e) => setKeywords(e.target.value)}
            disabled={locked}
          />
        </Field>
        <Field label="Center (optional)" htmlFor="discovery-center">
          <Input
            id="discovery-center"
            placeholder="Latitude, longitude"
            aria-describedby="discovery-area-help"
            value={center}
            onChange={(e) => setCenter(e.target.value)}
            disabled={locked}
          />
        </Field>
        <Field label="Radius in km (with a center)" htmlFor="discovery-radius">
          <Input
            id="discovery-radius"
            type="number"
            min={0.5}
            max={MAX_RADIUS_KM}
            step="any"
            placeholder="15"
            value={radius}
            onChange={(e) => setRadius(e.target.value)}
            disabled={locked}
          />
        </Field>
        <p id="discovery-area-help" className="text-xs text-muted-foreground sm:col-span-2">
          To search by distance, right-click the place in Google Maps and copy its coordinates.
          Location is then only a label.
        </p>
        <Field label="How many" htmlFor="discovery-quantity">
          <Input
            id="discovery-quantity"
            type="number"
            min={1}
            max={MAX_QUANTITY}
            value={quantity}
            onChange={(e) => setQuantity(e.target.value)}
            disabled={locked}
          />
        </Field>
      </div>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      <div className="flex items-center gap-3">
        <Button type="submit" disabled={locked}>
          {submitting ? "Starting..." : "Start discovery"}
        </Button>
        {disabled && (
          <p className="text-sm text-muted-foreground">A run is in progress. Please wait.</p>
        )}
      </div>
    </form>
  );
}

function RunRow({
  run,
  expanded,
  onToggle,
}: {
  run: DiscoveryRun;
  expanded: boolean;
  onToggle: () => void;
}) {
  const { criteria } = run;
  const what = [criteria.target_type || criteria.industry, ...criteria.keywords].join(" ");
  return (
    <li className="p-3 text-sm">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-medium">
            {what}{" "}
            {criteria.area
              ? `within ${criteria.area.radius_km} km of ${criteria.location}`
              : `in ${criteria.location}`}
          </p>
          <p
            className={cn(
              "text-xs",
              run.status === "failed" ? "text-red-600" : "text-muted-foreground",
            )}
            aria-live="polite"
          >
            {STATUS_LABEL[run.status]} · {run.status_message}
          </p>
          {isActive(run) && (
            <div
              className="mt-2 h-1.5 w-48 overflow-hidden rounded bg-muted"
              role="progressbar"
              aria-label="Discovery progress"
              aria-valuenow={run.progress}
              aria-valuemin={0}
              aria-valuemax={100}
            >
              <div
                className="h-full bg-primary transition-all"
                style={{ width: `${run.progress}%` }}
              />
            </div>
          )}
        </div>
        {run.status === "succeeded" && run.results_count > 0 && (
          <Button variant="outline" size="sm" onClick={onToggle} aria-expanded={expanded}>
            {expanded ? "Hide results" : "Show results"}
          </Button>
        )}
      </div>
      {expanded && run.status === "succeeded" && (
        <RunResults runId={run.id} provider={run.provider} />
      )}
    </li>
  );
}

function RunResults({ runId, provider }: { runId: string; provider: string }) {
  const query = useQuery({
    queryKey: ["discovery-run", runId],
    queryFn: () => getDiscoveryRun(runId),
  });
  if (query.isPending) return <p className="mt-2 text-xs text-muted-foreground">Loading...</p>;
  if (query.isError)
    return (
      <p role="alert" className="mt-2 text-xs text-red-600">
        {messageOf(query.error)}
      </p>
    );
  return (
    <div className="mt-3 space-y-2">
      <ul className="divide-y rounded-md border">
        {query.data.results.map((outcome) => (
          <OutcomeRow key={outcome.source_ref} outcome={outcome} />
        ))}
      </ul>
      {provider === "google_places" && (
        <p className="text-xs text-muted-foreground">Data from Google Maps</p>
      )}
    </div>
  );
}

function OutcomeRow({ outcome }: { outcome: DiscoveryOutcome }) {
  return (
    <li className="flex flex-wrap items-start justify-between gap-2 p-2 text-xs">
      <div className="min-w-0">
        {outcome.organization_id ? (
          <Link
            href={`/organizations/${outcome.organization_id}`}
            className="font-medium hover:underline"
          >
            {outcome.name}
          </Link>
        ) : (
          <span className="font-medium">{outcome.name}</span>
        )}
        <span className="text-muted-foreground">
          {[outcome.city, outcome.website].filter(Boolean).map((v) => ` · ${v}`)}
        </span>
        {outcome.reason && (
          <p className="text-muted-foreground">
            {outcome.reason}
            {outcome.duplicate_of_id && (
              <>
                {" "}
                <Link href={`/organizations/${outcome.duplicate_of_id}`} className="underline">
                  {outcome.duplicate_of_name ?? "Open existing"}
                </Link>
              </>
            )}
          </p>
        )}
      </div>
      <span className={cn("shrink-0 font-medium", OUTCOME_CLASS[outcome.status])}>
        {OUTCOME_LABEL[outcome.status]}
      </span>
    </li>
  );
}
