"use client";

/** Start the organization pipeline (13E) from its Overview tab, and see its latest run. */

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { listRuns, startRun } from "@/features/agents/pipeline-client";
import { ErrorNote } from "@/features/builder/ui";
import { listCampaigns } from "@/features/campaigns/campaign-client";
import { selectClass } from "@/features/leads/LeadDetail";
import { useCan } from "@/lib/permissions";

export function PipelinePanel({ orgId, product }: { orgId: string; product: string | null }) {
  const canRun = useCan("pipeline.run");
  const queryClient = useQueryClient();
  const [campaignId, setCampaignId] = useState("");
  const [language, setLanguage] = useState("en");
  const campaigns = useQuery({ queryKey: ["campaigns"], queryFn: listCampaigns });
  const runs = useQuery({ queryKey: ["pipeline-runs", "all"], queryFn: () => listRuns() });
  const latest = runs.data?.items.find((r) => r.organization_id === orgId);
  const start = useMutation({
    mutationFn: () => startRun(orgId, { campaign_id: campaignId || null, language }),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["pipeline-runs"] }),
  });
  const usable = (campaigns.data ?? []).filter(
    (c) => ["draft", "active", "paused"].includes(c.status) && (!product || c.product_key),
  );
  // A campaign for an existing product goes from research to the first message, with no proposal.
  const productRun = Boolean(product || usable.find((c) => c.id === campaignId)?.product_key);

  return (
    <div className="border-t pt-6">
      <h2 className="text-sm font-medium">Run the pipeline</h2>
      <p className="mt-1 text-sm text-muted-foreground">
        {productRun
          ? "Research, then the first message for the Institute OS campaign. It is sent only after you approve it."
          : "Research, workflows, opportunities and a proposal in one run, stopping for your review at each step. With a campaign it also writes the first message and sends it once you approve it."}
      </p>
      {canRun && (
        <div className="mt-3 flex flex-wrap items-end gap-3">
          <label className="text-sm">
            <span className="mb-1 block text-muted-foreground">
              {product ? `${product} campaign` : "Campaign (optional)"}
            </span>
            <select
              className={selectClass}
              value={campaignId}
              onChange={(event) => setCampaignId(event.target.value)}
            >
              <option value="">
                {product ? "Choose a campaign" : "None: stop after the proposal"}
              </option>
              {usable.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name} ({c.channel})
                </option>
              ))}
            </select>
          </label>
          {!productRun && (
            <label className="text-sm">
              <span className="mb-1 block text-muted-foreground">Proposal language</span>
              <select
                className={selectClass}
                value={language}
                onChange={(event) => setLanguage(event.target.value)}
              >
                <option value="en">English</option>
                <option value="hi">Hindi</option>
              </select>
            </label>
          )}
          <Button
            size="sm"
            disabled={start.isPending || Boolean(product && !campaignId)}
            onClick={() => start.mutate()}
          >
            Start run
          </Button>
        </div>
      )}
      {start.error && <ErrorNote error={start.error} />}
      {(start.data ?? latest) && (
        <p className="mt-3 text-sm">
          Latest run: {(start.data ?? latest)?.status}.{" "}
          <Link className="underline" href={`/agents/executions?run=${(start.data ?? latest)?.id}`}>
            Open in Agent runs
          </Link>
        </p>
      )}
    </div>
  );
}
