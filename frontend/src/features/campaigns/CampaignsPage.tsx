"use client";

import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { Plus } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Can } from "@/lib/permissions";
import { Empty, ErrorNote, Loading } from "@/features/builder/ui";
import { TARGET_STATUSES, listCampaigns } from "@/features/campaigns/campaign-client";
import { CHANNEL_LABELS, CampaignStatusBadge, hours, label } from "@/features/campaigns/ui";

/** Campaigns (8D): every campaign with its status and target counts. */
export function CampaignsPage() {
  const campaigns = useQuery({ queryKey: ["campaigns"], queryFn: listCampaigns });

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Campaigns</h1>
          <p className="text-sm text-muted-foreground">
            Pick organizations, check who may be contacted, review every draft, then send within the
            daily cap and sending hours. Nothing goes out without your approval.
          </p>
        </div>
        <Can permission="outreach.edit">
          <Button asChild>
            <Link href="/campaigns/new">
              <Plus /> New campaign
            </Link>
          </Button>
        </Can>
      </div>

      {campaigns.isPending ? (
        <Loading label="Loading campaigns" />
      ) : campaigns.isError ? (
        <ErrorNote error={campaigns.error} />
      ) : campaigns.data.length === 0 ? (
        <Empty>No campaigns yet. Create one to start reaching out.</Empty>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="bg-muted/50 text-left">
              <tr>
                <th className="px-3 py-2 font-medium">Campaign</th>
                <th className="px-3 py-2 font-medium">Status</th>
                <th className="px-3 py-2 font-medium">Channel</th>
                <th className="px-3 py-2 font-medium">Targets</th>
                <th className="px-3 py-2 font-medium">Daily cap · hours</th>
              </tr>
            </thead>
            <tbody>
              {campaigns.data.map((c) => (
                <tr key={c.id} className="border-t align-top">
                  <td className="px-3 py-2">
                    <Link href={`/campaigns/${c.id}`} className="font-medium hover:underline">
                      {c.name}
                    </Link>
                    {c.description && (
                      <p className="line-clamp-1 text-xs text-muted-foreground">{c.description}</p>
                    )}
                  </td>
                  <td className="px-3 py-2">
                    <CampaignStatusBadge status={c.status} />
                  </td>
                  <td className="px-3 py-2">
                    {CHANNEL_LABELS[c.channel]}
                    {c.language === "hi" && " · Hindi"}
                  </td>
                  <td className="px-3 py-2">
                    <span className="font-medium">{c.total_targets}</span>
                    <span className="block text-xs text-muted-foreground">
                      {TARGET_STATUSES.filter((s) => c.counts[s])
                        .map((s) => `${c.counts[s]} ${label(s).toLowerCase()}`)
                        .join(" · ") || "none yet"}
                    </span>
                  </td>
                  <td className="px-3 py-2 text-muted-foreground">
                    {c.daily_cap} a day · {hours(c.window_start_hour, c.window_end_hour)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
