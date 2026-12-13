"use client";

/** Agent controls (14C): the 13 agents with on or off, model tier, temperature and pinned prompt
 * versions, plus their last 7 days of use. Agents not built yet are listed as not available.
 * Changes apply from the next run. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Badge, ErrorNote, Loading } from "@/features/builder/ui";
import {
  listAgents,
  updateAgent,
  type Agent,
  type AgentUpdate,
} from "@/features/settings/settings-client";
import { useCan } from "@/lib/permissions";

const selectClass = "h-8 rounded-md border border-input bg-background px-2 text-sm";

function AgentCard({ agent }: { agent: Agent }) {
  const canManage = useCan("settings.manage");
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (body: AgentUpdate) => updateAgent(agent.key, body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["agents"] }),
  });
  const usage = agent.usage_7d;
  return (
    <li
      className={
        agent.available
          ? "rounded-lg border p-4"
          : "rounded-lg border border-dashed p-4 text-muted-foreground"
      }
    >
      <fieldset disabled={!canManage || undefined} className="contents">
        <div className="flex flex-wrap items-center gap-2">
          <span className="font-medium text-foreground">{agent.name}</span>
          <span className="text-xs">({agent.subphases})</span>
          {!agent.available ? (
            <Badge tone="muted">Not available yet</Badge>
          ) : agent.enabled ? (
            <Badge tone="green">On</Badge>
          ) : (
            <Badge tone="red">Off</Badge>
          )}
          {agent.available ? (
            <label className="ml-auto flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={agent.enabled}
                disabled={update.isPending}
                onChange={(event) => update.mutate({ enabled: event.target.checked })}
              />
              Enabled
            </label>
          ) : null}
        </div>
        <p className="mt-1 text-sm text-muted-foreground">{agent.description}</p>
        {agent.available && agent.uses_llm ? (
          <div className="mt-3 flex flex-wrap items-center gap-4 text-sm">
            <label className="flex items-center gap-2">
              Model
              <select
                className={selectClass}
                value={agent.model_tier ?? ""}
                disabled={update.isPending}
                onChange={(event) =>
                  update.mutate(
                    event.target.value
                      ? { model_tier: event.target.value as "fast" | "smart" }
                      : { clear_model_tier: true },
                  )
                }
              >
                <option value="">Each step&apos;s default</option>
                <option value="fast">Fast</option>
                <option value="smart">Smart</option>
              </select>
            </label>
            <label className="flex items-center gap-2">
              Temperature
              <select
                className={selectClass}
                value={agent.temperature === null ? "" : String(agent.temperature)}
                disabled={update.isPending}
                onChange={(event) =>
                  update.mutate(
                    event.target.value
                      ? { temperature: Number(event.target.value) }
                      : { clear_temperature: true },
                  )
                }
              >
                <option value="">Each step&apos;s default</option>
                {[0, 0.2, 0.4, 0.7, 1].map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
            </label>
            {agent.prompts.map((prompt) => (
              <label key={prompt.name} className="flex items-center gap-2">
                <span className="font-mono text-xs">{prompt.name}</span>
                <select
                  className={selectClass}
                  value={prompt.pinned ?? ""}
                  disabled={update.isPending || prompt.versions.length < 2}
                  onChange={(event) => {
                    const pinned = Object.fromEntries(
                      agent.prompts
                        .filter((p) => p.pinned !== null && p.name !== prompt.name)
                        .map((p) => [p.name, p.pinned as number]),
                    );
                    if (event.target.value) pinned[prompt.name] = Number(event.target.value);
                    update.mutate({ prompt_versions: pinned });
                  }}
                >
                  <option value="">Default</option>
                  {prompt.versions.map((v) => (
                    <option key={v} value={v}>
                      v{v}
                    </option>
                  ))}
                </select>
              </label>
            ))}
          </div>
        ) : null}
        {agent.available ? (
          <p className="mt-2 text-xs text-muted-foreground">
            Last 7 days: {usage.runs} runs, {usage.failed} failed, ${usage.cost_usd.toFixed(4)}.
            Autonomy: draft only.
          </p>
        ) : null}
        {update.isError ? <ErrorNote error={update.error} /> : null}
      </fieldset>
    </li>
  );
}

export function AgentControls() {
  const query = useQuery({ queryKey: ["agents"], queryFn: listAgents });
  if (query.isPending) return <Loading label="Loading agents" />;
  if (query.isError) return <ErrorNote error={query.error} />;
  return (
    <section className="space-y-3">
      <div>
        <h2 className="text-lg font-semibold">Agents</h2>
        <p className="text-sm text-muted-foreground">
          Changes apply from each agent&apos;s next run. A turned-off agent&apos;s jobs stop with a
          message saying so.
        </p>
      </div>
      <ul className="space-y-3">
        {query.data.items.map((agent) => (
          <AgentCard key={agent.key} agent={agent} />
        ))}
      </ul>
    </section>
  );
}
