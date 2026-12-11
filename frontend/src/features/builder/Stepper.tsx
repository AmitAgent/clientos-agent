"use client";

import type { StageName, StageState } from "@/features/builder/builder-client";
import { cn } from "@/lib/utils";

const DOT: Record<StageState["status"], string> = {
  not_started: "border-muted-foreground/40 bg-background",
  queued: "border-blue-500 bg-blue-100 animate-pulse",
  running: "border-blue-500 bg-blue-500 animate-pulse",
  succeeded: "border-green-600 bg-green-600",
  failed: "border-red-600 bg-red-600",
};

const STATUS_TEXT: Record<StageState["status"], string> = {
  not_started: "Not run",
  queued: "Queued",
  running: "Running",
  succeeded: "Done",
  failed: "Failed",
};

/** The seven builder stages in order, with status, version and staleness. Each step is a tab. */
export function Stepper({
  stages,
  selected,
  onSelect,
}: {
  stages: StageState[];
  selected: StageName;
  onSelect: (stage: StageName) => void;
}) {
  return (
    <ol
      role="tablist"
      aria-label="Builder stages"
      className="flex gap-1 overflow-x-auto pb-1 lg:grid lg:grid-cols-7 lg:gap-2"
    >
      {stages.map((stage, index) => (
        <li key={stage.stage} className="min-w-[8.5rem] lg:min-w-0">
          <button
            type="button"
            role="tab"
            aria-selected={selected === stage.stage}
            onClick={() => onSelect(stage.stage)}
            className={cn(
              "flex w-full flex-col items-start gap-1 rounded-md border p-2 text-left text-sm transition-colors",
              selected === stage.stage ? "border-primary bg-accent" : "hover:bg-accent/50",
              !stage.ready && stage.status === "not_started" && "opacity-60",
            )}
          >
            <span className="flex items-center gap-2">
              <span
                aria-hidden
                className={cn("inline-block h-3 w-3 rounded-full border-2", DOT[stage.status])}
              />
              <span className="text-xs text-muted-foreground">{index + 1}</span>
              <span className="font-medium">{stage.label}</span>
            </span>
            <span className="flex flex-wrap gap-1 text-xs text-muted-foreground">
              {STATUS_TEXT[stage.status]}
              {stage.artifact_version !== null && <span>· v{stage.artifact_version}</span>}
              {stage.stale && (
                <span
                  className="rounded bg-amber-100 px-1 text-amber-900 dark:bg-amber-950 dark:text-amber-200"
                  title="An earlier stage changed after this one ran. Run it again."
                >
                  stale
                </span>
              )}
            </span>
          </button>
        </li>
      ))}
    </ol>
  );
}
