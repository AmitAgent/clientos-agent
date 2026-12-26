"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Stepper } from "@/features/builder/Stepper";
import {
  getBuilder,
  isActive,
  startStage,
  type StageName,
  type StageState,
} from "@/features/builder/builder-client";
import {
  AutomationStage,
  BlueprintStage,
  ImpactStage,
  InefficienciesStage,
  OpportunitiesStage,
  WorkflowsStage,
} from "@/features/builder/stages";
import { messageOf } from "@/features/builder/ui";
import { ProposalStage } from "@/features/proposals/ProposalView";

const POLL_MS = 1500;

export const BUILDER_KEYS = [
  "builder",
  "builder-workflows",
  "builder-inefficiencies",
  "builder-opportunities",
  "builder-blueprint",
  "builder-automation",
  "builder-impact",
  "builder-proposals",
];

const STAGE_HELP: Record<StageName, string> = {
  workflows:
    "Map departments and workflows from the research and the industry pack. Every workflow starts as a hypothesis until you confirm it.",
  inefficiencies:
    "Find repetitive, manual or bottleneck steps in the workflows you did not reject. Figures are labelled assumptions.",
  opportunities:
    "Suggest automations the company can actually build (from approved capabilities knowledge), ranked by a transparent score. Accept the ones to build.",
  blueprint: "Design the software for the accepted opportunities only.",
  automation: "Compare each current workflow with the proposed one, with human checkpoints.",
  impact:
    "Estimate hours freed and build effort as ranges from labelled assumptions. The price band is for you only.",
  proposal:
    "Write a client-friendly proposal and a one-page summary, checked by the guardrail linter.",
};

/** The builder for one organization: a stage stepper, run controls and each stage's artifacts. */
export function BuilderPanel({ orgId, readOnly = false }: { orgId: string; readOnly?: boolean }) {
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<StageName>("workflows");
  const [language, setLanguage] = useState("en");
  const [startError, setStartError] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);

  const overview = useQuery({
    queryKey: ["builder", orgId],
    queryFn: () => getBuilder(orgId),
    refetchInterval: (query) =>
      query.state.data?.stages.some((s) => isActive(s.status)) ? POLL_MS : false,
  });

  const stages = overview.data?.stages ?? [];
  const running = stages.find((s) => isActive(s.status)) ?? null;

  function refreshAll() {
    for (const key of BUILDER_KEYS) void queryClient.invalidateQueries({ queryKey: [key, orgId] });
  }

  // When a stage in progress finishes, reload every artifact.
  const wasRunning = useRef(false);
  useEffect(() => {
    if (running) wasRunning.current = true;
    else if (wasRunning.current) {
      wasRunning.current = false;
      refreshAll();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running?.stage, running?.status]);

  async function run(stage: StageName) {
    setStarting(true);
    setStartError(null);
    try {
      await startStage(orgId, stage, language);
      await queryClient.invalidateQueries({ queryKey: ["builder", orgId] });
    } catch (error) {
      setStartError(messageOf(error));
    } finally {
      setStarting(false);
    }
  }

  if (overview.isPending) {
    return (
      <div
        className="h-40 animate-pulse rounded-lg bg-muted"
        role="status"
        aria-label="Loading builder"
      />
    );
  }
  if (overview.isError) {
    return (
      <div role="alert" className="rounded-lg border p-6 text-sm">
        <p className="font-medium">Could not load the builder</p>
        <p className="mt-1 text-muted-foreground">{messageOf(overview.error)}</p>
        <Button
          className="mt-3"
          variant="outline"
          size="sm"
          onClick={() => void overview.refetch()}
        >
          Try again
        </Button>
      </div>
    );
  }

  if (overview.data.product) {
    return (
      <div className="space-y-2 rounded-lg border p-6 text-sm">
        <p className="font-medium">This is a prospect for {overview.data.product}</p>
        <p className="text-muted-foreground">
          {overview.data.product} is an existing product, so there is nothing to design here. Use
          its campaign and the visit brief.
        </p>
        <p className="flex gap-4">
          <Link href={`/organizations/${orgId}/visit-brief`} className="underline">
            Visit brief
          </Link>
          <Link href="/campaigns" className="underline">
            Campaigns
          </Link>
        </p>
      </div>
    );
  }

  const current = stages.find((s) => s.stage === selected) ?? stages[0];

  return (
    <div className="space-y-6">
      <Stepper stages={stages} selected={selected} onSelect={setSelected} />
      <section role="tabpanel" aria-label={current.label} className="space-y-4">
        <StageHeader
          orgId={orgId}
          stage={current}
          running={running}
          readOnly={readOnly}
          starting={starting}
          language={language}
          onLanguage={setLanguage}
          onRun={() => void run(current.stage)}
        />
        {startError && (
          <p role="alert" className="text-sm text-red-600">
            {startError}
          </p>
        )}
        <StageBody stage={current.stage} orgId={orgId} readOnly={readOnly} onChanged={refreshAll} />
      </section>
    </div>
  );
}

function StageHeader({
  orgId,
  stage,
  running,
  readOnly,
  starting,
  language,
  onLanguage,
  onRun,
}: {
  orgId: string;
  stage: StageState;
  running: StageState | null;
  readOnly: boolean;
  starting: boolean;
  language: string;
  onLanguage: (value: string) => void;
  onRun: () => void;
}) {
  const ran = stage.status !== "not_started";
  const busy = running !== null;
  const disabledReason = readOnly
    ? "Merged organizations are read-only."
    : !stage.ready
      ? (stage.blocked_reason ?? "Its prerequisite is missing.")
      : busy
        ? `The ${running.label.toLowerCase()} stage is running.`
        : undefined;
  const summary = stage.latest_run?.summary ?? {};
  const adjustments = Array.isArray(summary.adjustments) ? (summary.adjustments as string[]) : [];

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-2xl">
          <h2 className="text-lg font-semibold">{stage.label}</h2>
          <p className="text-sm text-muted-foreground">{STAGE_HELP[stage.stage]}</p>
        </div>
        <div className="flex items-center gap-2">
          {stage.stage === "proposal" && (
            <label className="flex items-center gap-1 text-sm">
              <span className="text-muted-foreground">Language</span>
              <select
                value={language}
                onChange={(event) => onLanguage(event.target.value)}
                className="h-9 rounded-md border bg-background px-2"
              >
                <option value="en">English</option>
                <option value="hi">Hindi</option>
              </select>
            </label>
          )}
          <Button onClick={onRun} disabled={disabledReason !== undefined || starting}>
            {isActive(stage.status) ? "Running..." : ran ? "Run again" : "Run"}
          </Button>
        </div>
      </div>
      {disabledReason && !isActive(stage.status) && (
        <p className="text-sm text-muted-foreground">
          {disabledReason}
          {stage.stage === "workflows" && !stage.ready && (
            <>
              {" "}
              <Link className="underline" href={`/organizations/${orgId}?tab=research`}>
                Open research
              </Link>
            </>
          )}
        </p>
      )}
      {isActive(stage.status) && (
        <div role="status" aria-live="polite" className="h-2 overflow-hidden rounded-full bg-muted">
          <div className="h-full w-1/3 animate-pulse bg-primary" />
        </div>
      )}
      {stage.status === "failed" && stage.latest_run && (
        <p role="alert" className="rounded-md border border-red-200 p-3 text-sm text-red-700">
          The last run failed: {stage.latest_run.error ?? "unknown error"}
        </p>
      )}
      {stage.stale && (
        <p className="rounded-md border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900 dark:bg-amber-950 dark:text-amber-200">
          An earlier stage changed after this one ran. Run it again to bring it up to date.
        </p>
      )}
      {stage.status === "succeeded" && adjustments.length > 0 && (
        <details className="text-sm text-muted-foreground">
          <summary className="cursor-pointer">
            {adjustments.length} automatic correction{adjustments.length === 1 ? "" : "s"} to the
            model output
          </summary>
          <ul className="mt-1 list-disc pl-5">
            {adjustments.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

function StageBody({
  stage,
  orgId,
  readOnly,
  onChanged,
}: {
  stage: StageName;
  orgId: string;
  readOnly: boolean;
  onChanged: () => void;
}) {
  const props = { orgId, readOnly, onChanged };
  switch (stage) {
    case "workflows":
      return <WorkflowsStage {...props} />;
    case "inefficiencies":
      return <InefficienciesStage {...props} />;
    case "opportunities":
      return <OpportunitiesStage {...props} />;
    case "blueprint":
      return <BlueprintStage {...props} />;
    case "automation":
      return <AutomationStage {...props} />;
    case "impact":
      return <ImpactStage {...props} />;
    case "proposal":
      return <ProposalStage {...props} />;
  }
}
