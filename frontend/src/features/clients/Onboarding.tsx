"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Field } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { ErrorNote, Loading } from "@/features/builder/ui";
import type { ClientDetail } from "@/features/clients/clients-client";
import { request } from "@/features/organizations/client";
import { useCan } from "@/lib/permissions";

interface OnboardingData {
  product: string;
  owner_contact_id: string | null;
  package: string | null;
  fees_visible: boolean;
  setup_fee: string | null;
  recurring_fee: string | null;
  fee_period: string | null;
  currency: string;
  steps: { key: string; label: string; done: boolean; done_at: string | null }[];
  completed_at: string | null;
}

const selectClass = "h-9 w-full rounded-md border bg-transparent px-2 text-sm";

/** Handing a client over to Institute OS: who owns the account, what was agreed, what is done. */
export function Onboarding({ client, canEdit }: { client: ClientDetail; canEdit: boolean }) {
  const path = `/api/clients/${client.id}/onboarding`;
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["client", client.id, "onboarding"],
    queryFn: () => request<OnboardingData | null>(path),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["client", client.id] });
  const start = useMutation({
    mutationFn: () => request<OnboardingData>(path, { method: "POST", body: {} }),
    onSuccess: refresh,
  });
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      request<OnboardingData>(path, { method: "PATCH", body }),
    onSuccess: refresh,
  });
  const editable = canEdit && !client.reverted_at;

  if (query.isPending) return <Loading label="Loading onboarding" />;
  if (query.isError) return <ErrorNote error={query.error} />;
  const data = query.data;

  if (!data) {
    return (
      <div className="space-y-3">
        <p className="text-sm text-muted-foreground">
          Use this when the client is taking Institute OS. It records what was agreed and what is
          left to do; it does not create the institute&apos;s account.
        </p>
        {editable && (
          <Button size="sm" disabled={start.isPending} onClick={() => start.mutate()}>
            Start Institute OS onboarding
          </Button>
        )}
        {start.isError && <ErrorNote error={start.error} />}
      </div>
    );
  }

  const done = data.steps.filter((s) => s.done).length;
  return (
    <div className="space-y-6">
      <p className="text-sm text-muted-foreground">
        {data.completed_at
          ? `${data.product} onboarding completed on ${new Date(data.completed_at).toLocaleDateString()}.`
          : `${data.product} onboarding: ${done} of ${data.steps.length} steps done.`}{" "}
        Never write passwords or student records here.
      </p>

      <Agreed
        key={`${data.owner_contact_id}-${data.package}`}
        data={data}
        client={client}
        disabled={!editable || save.isPending}
        onSave={save.mutate}
      />
      {data.fees_visible && (
        <Fees
          key={`${data.setup_fee}-${data.recurring_fee}-${data.fee_period}`}
          data={data}
          path={`${path}/fees`}
          reverted={Boolean(client.reverted_at)}
          onSaved={refresh}
        />
      )}

      <fieldset className="space-y-2" disabled={!editable || save.isPending}>
        <legend className="mb-2 text-sm font-medium">Checklist</legend>
        {data.steps.map((step) => (
          <label key={step.key} className="flex items-start gap-2 text-sm">
            <input
              type="checkbox"
              className="mt-1"
              checked={step.done}
              onChange={(e) => save.mutate({ steps: { [step.key]: e.target.checked } })}
            />
            <span>
              {step.label}
              {step.done_at && (
                <span className="text-xs text-muted-foreground">
                  {" "}
                  ({new Date(step.done_at).toLocaleDateString()})
                </span>
              )}
            </span>
          </label>
        ))}
      </fieldset>
      {save.isError && <ErrorNote error={save.error} />}
    </div>
  );
}

function Agreed({
  data,
  client,
  disabled,
  onSave,
}: {
  data: OnboardingData;
  client: ClientDetail;
  disabled: boolean;
  onSave: (body: Record<string, unknown>) => void;
}) {
  const [owner, setOwner] = useState(data.owner_contact_id ?? "");
  const [plan, setPlan] = useState(data.package ?? "");
  return (
    <form
      className="grid items-end gap-3 sm:grid-cols-[1fr_1fr_auto]"
      aria-label="Owner and package"
      onSubmit={(e) => {
        e.preventDefault();
        onSave({ owner_contact_id: owner || null, package: plan.trim() || null });
      }}
    >
      <Field label="Account owner at the institute" htmlFor="onboarding-owner">
        <select
          id="onboarding-owner"
          className={selectClass}
          value={owner}
          disabled={disabled}
          onChange={(e) => setOwner(e.target.value)}
        >
          <option value="">Not decided</option>
          {client.contacts.map((c) => (
            <option key={c.contact_id} value={c.contact_id}>
              {c.name ?? c.email ?? c.phone ?? "Unnamed contact"}
            </option>
          ))}
        </select>
      </Field>
      <Field label="Package" htmlFor="onboarding-package">
        <Input
          id="onboarding-package"
          maxLength={200}
          value={plan}
          disabled={disabled}
          onChange={(e) => setPlan(e.target.value)}
        />
      </Field>
      <Button size="sm" type="submit" disabled={disabled}>
        Save
      </Button>
    </form>
  );
}

function Fees({
  data,
  path,
  reverted,
  onSaved,
}: {
  data: OnboardingData;
  path: string;
  reverted: boolean;
  onSaved: () => void;
}) {
  const canManage = useCan("billing.manage");
  const [setup, setSetup] = useState(data.setup_fee ?? "");
  const [recurring, setRecurring] = useState(data.recurring_fee ?? "");
  const [period, setPeriod] = useState(data.fee_period ?? "monthly");
  const save = useMutation({
    mutationFn: () =>
      request<OnboardingData>(path, {
        method: "PATCH",
        body: {
          setup_fee: setup.trim() || null,
          recurring_fee: recurring.trim() || null,
          fee_period: recurring.trim() ? period : null,
          currency: data.currency,
        },
      }),
    onSuccess: onSaved,
  });
  const disabled = !canManage || reverted || save.isPending;
  return (
    <form
      className="space-y-2"
      aria-label="Agreed fees"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <div className="grid items-end gap-3 sm:grid-cols-[1fr_1fr_1fr_auto]">
        <Field label={`Setup fee (${data.currency})`} htmlFor="onboarding-setup-fee">
          <Input
            id="onboarding-setup-fee"
            type="number"
            min={0}
            step="0.01"
            value={setup}
            disabled={disabled}
            onChange={(e) => setSetup(e.target.value)}
          />
        </Field>
        <Field label={`Recurring fee (${data.currency})`} htmlFor="onboarding-recurring-fee">
          <Input
            id="onboarding-recurring-fee"
            type="number"
            min={0}
            step="0.01"
            value={recurring}
            disabled={disabled}
            onChange={(e) => setRecurring(e.target.value)}
          />
        </Field>
        <Field label="Charged" htmlFor="onboarding-period">
          <select
            id="onboarding-period"
            className={selectClass}
            value={period}
            disabled={disabled}
            onChange={(e) => setPeriod(e.target.value)}
          >
            <option value="monthly">Monthly</option>
            <option value="quarterly">Quarterly</option>
            <option value="yearly">Yearly</option>
          </select>
        </Field>
        {canManage && (
          <Button size="sm" type="submit" disabled={disabled}>
            Save fees
          </Button>
        )}
      </div>
      <p className="text-xs text-muted-foreground">
        A record of what was agreed. It does not create invoices.
      </p>
      {save.isError && <ErrorNote error={save.error} />}
    </form>
  );
}
