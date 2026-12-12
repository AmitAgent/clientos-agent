/** Browser-side client for the Overview dashboard (14A). */

import { request } from "@/features/organizations/client";

export interface Overview {
  organizations: number;
  researched: number;
  contacted: number;
  messages: {
    sent: number;
    delivered: number;
    bounced: number;
    complained: number;
    delivery_rate: number | null;
    bounce_rate: number | null;
    complaint_rate: number | null;
  };
  replies: number;
  organizations_replied: number;
  interested: number;
  demos: { total: number; upcoming: number };
  needs_you: { interventions: number; drafts: number; pipeline_runs: number };
  funnel: { stage: string; label: string; count: number }[];
  activity: { day: string; sent: number; replies: number }[];
}

export const getOverview = () => request<Overview>("/api/overview");
