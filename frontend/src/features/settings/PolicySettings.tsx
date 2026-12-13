"use client";

/** Send policy (14B): daily cap, quiet hours, time zone, follow-ups and the first-touch window for
 * this workspace. The send policy (8G) uses them for the next message it checks. Approval stays
 * required in the MVP. */

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ErrorNote, Loading } from "@/features/builder/ui";
import { getPolicy, savePolicy, type Policy } from "@/features/settings/settings-client";
import { useCan } from "@/lib/permissions";

type Values = Record<string, string>;

const valuesOf = (policy: Policy): Values =>
  Object.fromEntries(policy.fields.map((f) => [f.key, String(f.value)]));

export function PolicySettings() {
  const canManage = useCan("settings.manage");
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: ["send-policy"], queryFn: getPolicy });
  const [form, setForm] = useState<Values | null>(null);
  useEffect(() => {
    if (query.data) setForm(valuesOf(query.data));
  }, [query.data]);
  const save = useMutation({
    mutationFn: savePolicy,
    onSuccess: (data) => queryClient.setQueryData(["send-policy"], data),
  });
  if (query.isPending || !form) return <Loading label="Loading the send policy" />;
  if (query.isError) return <ErrorNote error={query.error} />;
  const policy = query.data;

  const changes = () => {
    const out: Record<string, number | string | null> = {};
    for (const field of policy.fields) {
      const raw = form[field.key].trim();
      if (raw === String(field.value)) continue;
      out[field.key] = field.key === "send_timezone" ? raw : Number(raw);
    }
    return out;
  };

  return (
    <form
      className="mx-auto max-w-3xl space-y-4 rounded-lg border p-5"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate(changes());
      }}
    >
      <fieldset disabled={!canManage} className="space-y-4">
        <div>
          <h2 className="text-lg font-semibold">Send policy</h2>
          <p className="text-sm text-muted-foreground">
            Every message is checked against these before it is sent. Every message still waits for
            your approval.
          </p>
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          {policy.fields.map((field) => (
            <label key={field.key} className="space-y-1 text-sm" htmlFor={`policy-${field.key}`}>
              <span className="block">{field.label}</span>
              <div className="flex items-center gap-2">
                <Input
                  id={`policy-${field.key}`}
                  type={field.key === "send_timezone" ? "text" : "number"}
                  min={field.min ?? undefined}
                  max={field.max ?? undefined}
                  value={form[field.key]}
                  onChange={(event) => setForm({ ...form, [field.key]: event.target.value })}
                />
                {field.overridden ? (
                  <button
                    type="button"
                    className="whitespace-nowrap text-xs text-muted-foreground underline"
                    onClick={() => save.mutate({ [field.key]: null })}
                  >
                    Reset to {String(field.default)}
                  </button>
                ) : null}
              </div>
            </label>
          ))}
        </div>
        <fieldset className="space-y-1 text-sm">
          <legend className="mb-1">Autonomy</legend>
          {policy.autonomy_levels.map((level) => (
            <label key={level.value} className="flex items-center gap-2">
              <input
                type="radio"
                name="autonomy"
                checked={policy.autonomy === level.value}
                disabled={!level.available}
                readOnly
              />
              <span className={level.available ? "" : "text-muted-foreground"}>
                {level.label}
                {level.available ? "" : " (after the MVP)"}
              </span>
            </label>
          ))}
        </fieldset>
        {save.isError ? <ErrorNote error={save.error} /> : null}
        {canManage ? (
          <div className="flex items-center gap-3">
            <Button type="submit" disabled={save.isPending || Object.keys(changes()).length === 0}>
              {save.isPending ? "Saving…" : "Save"}
            </Button>
            {save.isSuccess ? <span className="text-sm text-muted-foreground">Saved.</span> : null}
          </div>
        ) : (
          <p className="text-sm text-muted-foreground">Only an owner or admin can change these.</p>
        )}
      </fieldset>
    </form>
  );
}
