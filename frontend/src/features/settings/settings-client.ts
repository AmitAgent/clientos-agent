/** Browser-side client for Settings (14B) and Agent Management (14C). */

import { request } from "@/features/organizations/client";

export interface TestResult {
  ok: boolean;
  at: string;
  message: string;
  ms: number;
}

export interface Integration {
  key: string;
  name: string;
  configured: boolean;
  provider: string | null;
  details: Record<string, unknown>;
  last_test: TestResult | null;
  testable: boolean;
}

export interface PolicyField {
  key: string;
  label: string;
  value: number | string;
  default: number | string;
  overridden: boolean;
  min: number | null;
  max: number | null;
}

export interface Policy {
  fields: PolicyField[];
  require_approval: boolean;
  autonomy: string;
  autonomy_levels: { value: string; label: string; available: boolean }[];
}

export const listIntegrations = () =>
  request<{ items: Integration[] }>("/api/settings/integrations");
export const testIntegration = (key: string) =>
  request<TestResult>(`/api/settings/integrations/${key}/test`, { method: "POST" });
export const sendTestEmail = () =>
  request<TestResult>("/api/settings/test-email", { method: "POST", body: {} });
export const getPolicy = () => request<Policy>("/api/settings/policy");
export const savePolicy = (changes: Record<string, number | string | null>) =>
  request<Policy>("/api/settings/policy", { method: "PUT", body: changes });

export interface AgentPrompt {
  name: string;
  versions: number[];
  pinned: number | null;
}

export interface Agent {
  key: string;
  name: string;
  description: string;
  subphases: string;
  available: boolean;
  uses_llm: boolean;
  enabled: boolean;
  model_tier: "fast" | "smart" | null;
  temperature: number | null;
  autonomy: string;
  prompts: AgentPrompt[];
  usage_7d: { runs: number; failed: number; cost_usd: number };
}

export interface AgentUpdate {
  enabled?: boolean;
  model_tier?: "fast" | "smart";
  clear_model_tier?: boolean;
  temperature?: number;
  clear_temperature?: boolean;
  prompt_versions?: Record<string, number>;
}

export const listAgents = () => request<{ items: Agent[] }>("/api/agents");
export const updateAgent = (key: string, body: AgentUpdate) =>
  request<Agent>(`/api/agents/${key}`, { method: "PATCH", body });
