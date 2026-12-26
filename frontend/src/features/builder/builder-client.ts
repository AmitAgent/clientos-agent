/** Browser-side client for the AI Software Solution Builder (6C-6O). It calls the Next proxy. */

import { request } from "@/features/organizations/client";

export type StageName =
  | "workflows"
  | "inefficiencies"
  | "opportunities"
  | "blueprint"
  | "automation"
  | "impact"
  | "proposal";

export type RunStatus = "queued" | "running" | "succeeded" | "failed";

export interface BuilderRun {
  id: string;
  stage: StageName;
  status: RunStatus;
  artifact_version: number | null;
  summary: Record<string, unknown>;
  error: string | null;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
}

export interface StageState {
  stage: StageName;
  label: string;
  status: "not_started" | RunStatus;
  ready: boolean;
  blocked_reason: string | null;
  stale: boolean;
  artifact_version: number | null;
  latest_run: BuilderRun | null;
}

export interface BuilderOverview {
  organization_id: string;
  /** The existing product this organization is a prospect for; the builder does not apply then. */
  product: string | null;
  stages: StageState[];
}

export interface WorkflowStep {
  key: string;
  description: string;
  actor: string;
  tool: string;
  manual: boolean;
}

export type WorkflowStatus = "hypothesized" | "confirmed" | "rejected";

export interface Workflow {
  id: string;
  lineage_id: string;
  version: number;
  status: WorkflowStatus;
  source: "agent" | "owner";
  basis: "sourced" | "hypothesis";
  department: string;
  name: string;
  description: string;
  steps: WorkflowStep[];
  actors: string[];
  tools: string[];
  evidence: string[];
  pack_workflow: string | null;
  review_note: string | null;
  reviewed_at: string | null;
  created_at: string;
}

export interface WorkflowInput {
  department: string;
  name: string;
  description?: string;
  steps: { description: string; actor?: string; tool?: string; manual?: boolean }[];
  note?: string | null;
}

export interface WorkflowUpdate {
  status?: "confirmed" | "rejected" | "reopen";
  note?: string | null;
  department?: string;
  name?: string;
  description?: string;
  steps?: WorkflowInput["steps"];
}

export interface Assumption {
  name: string;
  low: number;
  base: number;
  high: number;
  unit: string;
  basis: string;
  label: string;
  note?: string;
  source?: string;
  applies_to?: string;
}

export interface Inefficiency {
  id: string;
  version: number;
  workflow_id: string | null;
  workflow_name: string | null;
  workflow_status: string;
  category: string;
  title: string;
  description: string;
  step_keys: string[];
  basis: string;
  evidence: string[];
  assumptions: Assumption[];
  rank: number;
  rank_score: number;
}

export type OpportunityStatus = "suggested" | "accepted" | "rejected";

export interface Opportunity {
  id: string;
  lineage_id: string;
  version: number;
  generation: number;
  status: OpportunityStatus;
  title: string;
  problem: string;
  automation: string;
  business_value: string;
  effort: string;
  modules: string[];
  assumptions: Assumption[];
  inefficiency_ids: string[];
  capabilities: { chunk_id: string; document_id: string; citation: string; score: number }[];
  score_components: Record<string, number>;
  score: number;
  rationale: string;
  rank: number;
  manual_rank: number | null;
  review_note: string | null;
  reviewed_at: string | null;
}

export interface BlueprintContent {
  title: string;
  summary: string;
  modules: { name: string; purpose: string; opportunities: number[] }[];
  key_screens: { name: string; module: string; purpose: string; users: string[] }[];
  data_entities: { name: string; module: string; fields: string[] }[];
  user_roles: { name: string; description: string }[];
  integrations: { name: string; purpose: string; required: boolean }[];
  automation_triggers: {
    name: string;
    module: string;
    when: string;
    action: string;
    human_approval: boolean;
  }[];
  delivery_phases: { name: string; modules: string[]; goal: string }[];
  risks: { risk: string; mitigation: string }[];
  out_of_scope: string[];
}

export interface Blueprint {
  id: string;
  version: number;
  is_current: boolean;
  title: string;
  opportunity_ids: string[];
  content: BlueprintContent;
  adjustments: string[];
  created_at: string;
}

export interface ProposedStep {
  key: string;
  description: string;
  actor: string;
  automated: boolean;
  maps_to: string[];
  new: boolean;
  human_checkpoint: boolean;
}

export interface Automation {
  id: string;
  version: number;
  blueprint_id: string;
  opportunity_id: string | null;
  workflow_id: string | null;
  workflow_status: string;
  name: string;
  trigger: string;
  approver: string;
  current_steps: WorkflowStep[];
  proposed_steps: ProposedStep[];
  adjustments: string[];
}

export interface Range {
  low: number;
  base: number;
  high: number;
}

export interface Impact {
  id: string;
  version: number;
  blueprint_id: string;
  workload: {
    automation_id: string;
    name: string;
    workflow_status: string;
    automated_share: number;
    inputs: Record<"frequency" | "minutes" | "people", Assumption>;
    hours_saved_per_month: Range;
  }[];
  hours_saved: Range & { unit: string };
  build_effort: Range & {
    unit: string;
    items: { kind: string; name: string; person_days?: Range; share?: Range }[];
  };
  assumptions: Assumption[];
  overrides: Record<string, Partial<Record<"frequency" | "minutes" | "people", Range>>>;
  price_band: (Range & { currency: string; day_rate: Range; visibility: string }) | null;
  price_note: string | null;
  created_at: string;
}

export interface ProposalSection {
  key: string;
  title: string;
  body: string;
}

export interface Violation {
  rule: string;
  message: string;
  section: string | null;
  excerpt: string;
  start: number;
  end: number;
  source: "rule" | "judge";
  overridden: boolean;
  override_reason: string | null;
}

export type ProposalStatus = "draft" | "approved" | "sent" | "archived";

export interface Proposal {
  id: string;
  organization_id: string;
  version: number;
  is_current: boolean;
  status: ProposalStatus;
  title: string;
  language: string;
  sections: ProposalSection[];
  one_page: ProposalSection[];
  lint: {
    passed: boolean;
    blocking: number;
    violations: Violation[];
    checked_at: string | null;
    judge: boolean;
  };
  edited: boolean;
  blueprint_id: string | null;
  estimate_id: string | null;
  approved_at: string | null;
  sent_at: string | null;
  created_at: string;
}

export const isActive = (status: string | undefined) => status === "queued" || status === "running";

const org = (orgId: string) => `/api/organizations/${orgId}`;
const builder = (orgId: string) => `${org(orgId)}/builder`;

export const getBuilder = (orgId: string) => request<BuilderOverview>(builder(orgId));
export const startStage = (orgId: string, stage: StageName, language = "en") =>
  request<BuilderRun>(
    `${builder(orgId)}/${stage}${stage === "proposal" ? `?language=${language}` : ""}`,
    { method: "POST" },
  );

export const listWorkflows = (orgId: string) => request<Workflow[]>(`${org(orgId)}/workflows`);
export const addWorkflow = (orgId: string, body: WorkflowInput) =>
  request<Workflow>(`${org(orgId)}/workflows`, { method: "POST", body });
export const updateWorkflow = (orgId: string, id: string, body: WorkflowUpdate) =>
  request<Workflow>(`${org(orgId)}/workflows/${id}`, { method: "PATCH", body });

export const listInefficiencies = (orgId: string) =>
  request<Inefficiency[]>(`${builder(orgId)}/inefficiencies`);

export const listOpportunities = (orgId: string) =>
  request<Opportunity[]>(`${builder(orgId)}/opportunities`);
export const reviewOpportunity = (
  orgId: string,
  id: string,
  status: OpportunityStatus,
  note?: string,
) =>
  request<Opportunity>(`${builder(orgId)}/opportunities/${id}`, {
    method: "PATCH",
    body: { status, note: note ?? null },
  });
export const orderOpportunities = (orgId: string, ids: string[]) =>
  request<Opportunity[]>(`${builder(orgId)}/opportunities/order`, {
    method: "PUT",
    body: { ids },
  });

export const getBlueprint = (orgId: string) => request<Blueprint>(`${builder(orgId)}/blueprint`);
export const listAutomation = (orgId: string) =>
  request<Automation[]>(`${builder(orgId)}/automation`);
export const getImpact = (orgId: string) => request<Impact>(`${builder(orgId)}/impact`);
export const setImpactOverrides = (orgId: string, overrides: Impact["overrides"]) =>
  request<Impact>(`${builder(orgId)}/impact/overrides`, { method: "PUT", body: { overrides } });

export const listProposals = (orgId: string) => request<Proposal[]>(`${builder(orgId)}/proposals`);
export const editProposal = (
  id: string,
  body: { title?: string; sections?: ProposalSection[]; one_page?: ProposalSection[] },
) => request<Proposal>(`/api/proposals/${id}`, { method: "PATCH", body });
export const overrideViolation = (
  id: string,
  body: { rule: string; excerpt: string; section: string | null; reason: string },
) => request<Proposal>(`/api/proposals/${id}/overrides`, { method: "POST", body });
export const setProposalStatus = (id: string, status: ProposalStatus) =>
  request<Proposal>(`/api/proposals/${id}/status`, { method: "POST", body: { status } });
export const exportUrl = (id: string, format: "pdf" | "html") =>
  `/api/proposals/${id}/export?format=${format}`;
