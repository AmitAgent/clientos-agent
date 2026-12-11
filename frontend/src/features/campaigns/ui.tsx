"use client";

import { useQueryClient } from "@tanstack/react-query";

import { Badge, type Tone } from "@/features/builder/ui";
import type {
  CampaignStatus,
  Channel,
  DraftStatus,
  TargetStatus,
} from "@/features/campaigns/campaign-client";

const CAMPAIGN_TONES: Record<CampaignStatus, Tone> = {
  draft: "muted",
  active: "green",
  paused: "amber",
  completed: "blue",
  archived: "muted",
};

const TARGET_TONES: Record<TargetStatus, Tone> = {
  pending: "muted",
  drafted: "violet",
  approved: "blue",
  sent: "green",
  replied: "green",
  declined: "red",
  skipped: "amber",
};

const DRAFT_TONES: Record<DraftStatus, Tone> = {
  draft: "muted",
  pending_approval: "amber",
  approved: "blue",
  rejected: "red",
  queued: "violet",
  sent: "green",
  cancelled: "muted",
};

export const CHANNEL_LABELS: Record<Channel, string> = {
  email: "Email",
  whatsapp: "WhatsApp",
  sms: "SMS",
  voice: "Voice",
};

export const label = (value: string) => {
  const text = value.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
};

export const hours = (start: number, end: number) =>
  `${String(start).padStart(2, "0")}:00 to ${String(end % 24).padStart(2, "0")}:00`;

export function CampaignStatusBadge({ status }: { status: CampaignStatus }) {
  return <Badge tone={CAMPAIGN_TONES[status]}>{label(status)}</Badge>;
}

export function TargetStatusBadge({ status }: { status: TargetStatus }) {
  return <Badge tone={TARGET_TONES[status]}>{label(status)}</Badge>;
}

export function DraftStatusBadge({ status }: { status: DraftStatus }) {
  return (
    <Badge tone={DRAFT_TONES[status]}>
      {status === "pending_approval" ? "Waiting for approval" : label(status)}
    </Badge>
  );
}

/** Refetch everything that shows campaigns, targets or drafts. */
export function useCampaignRefresh() {
  const client = useQueryClient();
  return () =>
    Promise.all([
      client.invalidateQueries({ queryKey: ["campaigns"] }),
      client.invalidateQueries({ queryKey: ["campaign"] }),
      client.invalidateQueries({ queryKey: ["campaign-targets"] }),
      client.invalidateQueries({ queryKey: ["draft"] }),
    ]);
}
