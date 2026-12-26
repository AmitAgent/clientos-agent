"use client";

import { useState, type FormEvent } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Field, textareaClass } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { messageOf } from "@/features/builder/ui";
import {
  createCampaign,
  type Campaign,
  type CampaignPayload,
  type Channel,
  type TargetsAdded,
} from "@/features/campaigns/campaign-client";
import { TargetPicker } from "@/features/campaigns/TargetPicker";
import { CHANNEL_LABELS, useCampaignRefresh } from "@/features/campaigns/ui";
import { ApiRequestError } from "@/features/organizations/client";
import { selectClass } from "@/features/leads/LeadDetail";
import { cn } from "@/lib/utils";

const STEPS = ["Details", "Targets", "Review"] as const;

const DEFAULTS: CampaignPayload = {
  name: "",
  description: "",
  channel: "email",
  language: "en",
  daily_cap: 20,
  window_start_hour: 10,
  window_end_hour: 18,
};

/** New campaign (8D): details, then targets from filters, then review. The campaign is saved as a
 * draft after the first step; it sends nothing until it is activated and drafts are approved. */
export function NewCampaign() {
  const router = useRouter();
  const refresh = useCampaignRefresh();
  const [step, setStep] = useState(0);
  const [values, setValues] = useState<CampaignPayload>(DEFAULTS);
  const [campaign, setCampaign] = useState<Campaign | null>(null);
  const [added, setAdded] = useState<TargetsAdded[]>([]);

  const create = useMutation({
    mutationFn: () => createCampaign({ ...values, description: values.description || null }),
    onSuccess: async (created) => {
      setCampaign(created);
      setStep(1);
      await refresh();
    },
  });

  const fieldErrors = create.error instanceof ApiRequestError ? create.error.fieldErrors : {};
  const submit = (event: FormEvent) => {
    event.preventDefault();
    create.mutate();
  };
  const set = <K extends keyof CampaignPayload>(key: K, value: CampaignPayload[K]) =>
    setValues({ ...values, [key]: value });

  const total = added.reduce((n, r) => n + r.added, 0);
  const eligible = added.reduce((n, r) => n + r.eligible, 0);
  const skipped = added.reduce((n, r) => n + r.skipped, 0);

  return (
    <div className="max-w-4xl space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">New campaign</h1>
        <ol className="mt-3 flex gap-2 text-sm" aria-label="Steps">
          {STEPS.map((name, index) => (
            <li
              key={name}
              aria-current={index === step ? "step" : undefined}
              className={cn(
                "rounded-full border px-3 py-0.5",
                index === step ? "border-primary bg-accent font-medium" : "text-muted-foreground",
              )}
            >
              {index + 1}. {name}
            </li>
          ))}
        </ol>
      </div>

      {step === 0 && (
        <form onSubmit={submit} className="space-y-4" noValidate>
          <Field label="Name" htmlFor="c-name" error={fieldErrors.name}>
            <Input
              id="c-name"
              required
              value={values.name}
              onChange={(e) => set("name", e.target.value)}
            />
          </Field>
          <Field label="Description (optional)" htmlFor="c-description">
            <textarea
              id="c-description"
              className={textareaClass}
              value={values.description ?? ""}
              onChange={(e) => set("description", e.target.value)}
            />
          </Field>
          <div className="flex flex-wrap gap-4">
            <Field label="Channel" htmlFor="c-channel">
              <select
                id="c-channel"
                className={selectClass}
                value={values.channel}
                onChange={(e) => set("channel", e.target.value as Channel)}
              >
                {(["email", "whatsapp"] as const).map((c) => (
                  <option key={c} value={c}>
                    {CHANNEL_LABELS[c]}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Selling" htmlFor="c-product">
              <select
                id="c-product"
                className={selectClass}
                value={values.product_key ?? ""}
                onChange={(e) => set("product_key", e.target.value ? "institute_os" : null)}
              >
                <option value="">Custom software</option>
                <option value="institute_os">Institute OS</option>
              </select>
            </Field>
            <Field label="Language" htmlFor="c-language">
              <select
                id="c-language"
                className={selectClass}
                value={values.language}
                onChange={(e) => set("language", e.target.value as "en" | "hi")}
              >
                <option value="en">English</option>
                <option value="hi">Hindi</option>
              </select>
            </Field>
            <Field label="Daily cap" htmlFor="c-cap" error={fieldErrors.daily_cap}>
              <Input
                id="c-cap"
                type="number"
                min={1}
                max={500}
                className="w-28"
                value={values.daily_cap}
                onChange={(e) => set("daily_cap", Number(e.target.value))}
              />
            </Field>
            <Field label="Send from (hour)" htmlFor="c-start" error={fieldErrors.window_start_hour}>
              <Input
                id="c-start"
                type="number"
                min={0}
                max={23}
                className="w-28"
                value={values.window_start_hour}
                onChange={(e) => set("window_start_hour", Number(e.target.value))}
              />
            </Field>
            <Field label="Send until (hour)" htmlFor="c-end" error={fieldErrors.window_end_hour}>
              <Input
                id="c-end"
                type="number"
                min={1}
                max={24}
                className="w-28"
                value={values.window_end_hour}
                onChange={(e) => set("window_end_hour", Number(e.target.value))}
              />
            </Field>
          </div>
          <p className="text-xs text-muted-foreground">
            Hours are India time. Workspace quiet hours and caps also apply to every send.
          </p>
          {create.isError && (
            <p role="alert" className="text-sm text-red-600">
              {messageOf(create.error)}
            </p>
          )}
          <div className="flex gap-2">
            <Button type="submit" disabled={create.isPending || !values.name.trim()}>
              {create.isPending ? "Saving..." : "Save and pick targets"}
            </Button>
            <Button variant="ghost" asChild>
              <Link href="/campaigns">Cancel</Link>
            </Button>
          </div>
        </form>
      )}

      {step === 1 && campaign && (
        <div className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Filter organizations and add them. Each one is checked against suppressions and consent
            now; those that may not be contacted are kept as skipped, with the reason.
          </p>
          <TargetPicker
            campaignId={campaign.id}
            productKey={campaign.product_key}
            onAdded={(result) => setAdded((list) => [...list, result])}
          />
          <div className="flex gap-2">
            <Button type="button" onClick={() => setStep(2)} disabled={total === 0}>
              Continue
            </Button>
            <Button variant="ghost" type="button" onClick={() => setStep(2)}>
              Skip for now
            </Button>
          </div>
        </div>
      )}

      {step === 2 && campaign && (
        <div className="space-y-4">
          <dl className="grid grid-cols-2 gap-3 rounded-lg border p-4 text-sm sm:grid-cols-4">
            <div>
              <dt className="text-muted-foreground">Campaign</dt>
              <dd className="font-medium">{campaign.name}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Targets added</dt>
              <dd className="font-medium">{total}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">May be contacted</dt>
              <dd className="font-medium">{eligible}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Skipped</dt>
              <dd className="font-medium">{skipped}</dd>
            </div>
          </dl>
          <p className="text-sm text-muted-foreground">
            The campaign is saved as a draft. Open it to write messages, review and approve them,
            and activate it when you are ready to send.
          </p>
          <Button type="button" onClick={() => router.push(`/campaigns/${campaign.id}`)}>
            Open campaign
          </Button>
        </div>
      )}
    </div>
  );
}
