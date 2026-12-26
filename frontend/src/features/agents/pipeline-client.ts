/** Browser-side client for pipeline runs (13E, 13F). It calls the Next proxy, never FastAPI. */

import { request } from "@/features/organizations/client";

export type RunStatus =
  | "queued"
  | "running"
  | "waiting"
  | "paused"
  | "failed"
  | "budget_exceeded"
  | "cancelled"
  | "succeeded";

export interface PipelineEvent {
  node: string;
  status: string;
  at: string;
  ms: number | null;
  detail: string | null;
}

export interface Gate {
  gate: string;
  message: string;
  error?: string | null;
  actions?: string[];
  reasons?: string[];
  opportunities?: { id: string; title: string; status: string }[];
  proposal_id?: string | null;
  draft_id?: string | null;
  campaign_id?: string | null;
  workflows?: number;
}

export interface PipelineRun {
  id: string;
  organization_id: string;
  organization_name: string | null;
  status: RunStatus;
  control: string | null;
  current_node: string | null;
  gate: Gate | null;
  options: { campaign_id?: string | null; product_key?: string | null; language?: string };
  state: Record<string, unknown>;
  history: PipelineEvent[];
  error: string | null;
  cost_usd: number;
  llm_calls: number;
  job_id: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface Execution {
  id: string;
  agent: string;
  status: string;
  model: string | null;
  tier: string | null;
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  cost_known: boolean;
  latency_ms: number;
  error: string | null;
  prompt_name: string | null;
  prompt_version: number | null;
  created_at: string;
}

export interface PipelineRunDetail extends PipelineRun {
  executions: Execution[];
}

export interface PipelineRunPage {
  items: PipelineRun[];
  total: number;
  active: number;
  limit: number;
  spent_today_usd: number;
  daily_budget_usd: number;
  max_concurrent: number;
}

export interface GateAnswer {
  action?: "continue" | "retry";
  accept?: string[];
  reject?: string[];
  approve?: boolean;
}

export function listRuns(status?: string) {
  const query = status ? `?status=${encodeURIComponent(status)}` : "";
  return request<PipelineRunPage>(`/api/pipeline/runs${query}`);
}

export function getRun(id: string) {
  return request<PipelineRunDetail>(`/api/pipeline/runs/${id}`);
}

export function startRun(orgId: string, body: { campaign_id?: string | null; language?: string }) {
  return request<PipelineRun>(`/api/organizations/${orgId}/pipeline`, { method: "POST", body });
}

export function runAction(id: string, action: "pause" | "cancel" | "retry") {
  return request<PipelineRun>(`/api/pipeline/runs/${id}/${action}`, { method: "POST" });
}

export function answerGate(id: string, answer: GateAnswer) {
  return request<PipelineRun>(`/api/pipeline/runs/${id}/resume`, {
    method: "POST",
    body: answer,
  });
}

/** Human names for graph nodes. */
export const NODE_LABELS: Record<string, string> = {
  research: "Research",
  classify: "Classify",
  validate: "Validate",
  research_review: "Research review",
  workflows: "Workflows",
  workflows_gate: "Workflows review",
  inefficiencies: "Inefficiencies",
  opportunities: "Opportunities",
  opportunities_gate: "Opportunities review",
  blueprint: "Blueprint",
  automation: "Automation design",
  impact: "Impact estimate",
  proposal: "Proposal",
  proposal_gate: "Proposal approval",
  outreach_draft: "First message",
  draft_gate: "Message approval",
  draft_approval: "Message approval",
  send: "Send",
};

/** The pipeline's main steps in order, for the progress strip. */
export const STEPS = [
  "research",
  "classify",
  "validate",
  "workflows",
  "inefficiencies",
  "opportunities",
  "blueprint",
  "automation",
  "impact",
  "proposal",
  "outreach_draft",
  "send",
];
