"use client";

import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ErrorNote, Loading } from "@/features/builder/ui";
import {
  getPreferences,
  savePreferences,
  type Preferences,
  type Urgency,
} from "@/features/intervention/intervention-client";

const selectClass = "h-9 rounded-md border border-input bg-background px-2 text-sm";
const HOURS = Array.from({ length: 24 }, (_, hour) => hour);

/** Notification preferences (12E): owner email on or off, where it goes, from which urgency,
 * quiet hours (everything but high urgency waits until they end) and digests. */
export function NotificationSettings() {
  const queryClient = useQueryClient();
  const current = useQuery({ queryKey: ["notification-preferences"], queryFn: getPreferences });
  const [form, setForm] = useState<Preferences | null>(null);
  useEffect(() => {
    if (current.data) setForm(current.data);
  }, [current.data]);
  const save = useMutation({
    mutationFn: (body: Preferences) => savePreferences(body),
    onSuccess: (data) => queryClient.setQueryData(["notification-preferences"], data),
  });
  if (current.isPending || !form) return <Loading label="Loading notification settings" />;
  if (current.isError) return <ErrorNote error={current.error} />;
  const set = <K extends keyof Preferences>(key: K, value: Preferences[K]) =>
    setForm({ ...form, [key]: value });

  return (
    <form
      className="max-w-xl space-y-4 rounded-md border p-4"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate(form);
      }}
    >
      <div>
        <h2 className="text-lg font-semibold">Notifications</h2>
        <p className="text-sm text-muted-foreground">
          Escalations always appear in the app. These settings decide when you also get an email.
        </p>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={form.email_enabled}
          onChange={(event) => set("email_enabled", event.target.checked)}
        />
        Email me
      </label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-sm" htmlFor="pref-email">
          <span className="block">Send to (empty: my account email)</span>
          <Input
            id="pref-email"
            type="email"
            value={form.email_address ?? ""}
            onChange={(event) => set("email_address", event.target.value || null)}
          />
        </label>
        <label className="space-y-1 text-sm" htmlFor="pref-urgency">
          <span className="block">Email from urgency</span>
          <select
            id="pref-urgency"
            className={selectClass}
            value={form.email_min_urgency}
            onChange={(event) => set("email_min_urgency", event.target.value as Urgency)}
          >
            <option value="low">Low and up</option>
            <option value="normal">Normal and up</option>
            <option value="high">High only</option>
          </select>
        </label>
        <label className="space-y-1 text-sm" htmlFor="pref-quiet-start">
          <span className="block">Quiet from</span>
          <select
            id="pref-quiet-start"
            className={selectClass}
            value={form.quiet_start_hour}
            onChange={(event) => set("quiet_start_hour", Number(event.target.value))}
          >
            {HOURS.map((hour) => (
              <option key={hour} value={hour}>{`${hour}:00`}</option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-sm" htmlFor="pref-quiet-end">
          <span className="block">Quiet until (same hour: no quiet hours)</span>
          <select
            id="pref-quiet-end"
            className={selectClass}
            value={form.quiet_end_hour}
            onChange={(event) => set("quiet_end_hour", Number(event.target.value))}
          >
            {HOURS.map((hour) => (
              <option key={hour} value={hour}>{`${hour}:00`}</option>
            ))}
          </select>
        </label>
        <label className="space-y-1 text-sm" htmlFor="pref-timezone">
          <span className="block">Time zone</span>
          <Input
            id="pref-timezone"
            value={form.timezone}
            onChange={(event) => set("timezone", event.target.value)}
          />
        </label>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={form.digest}
          onChange={(event) => set("digest", event.target.checked)}
        />
        Combine what waited through quiet hours into one email
      </label>
      <div className="flex items-center gap-3">
        <Button type="submit" size="sm" disabled={save.isPending}>
          Save
        </Button>
        {save.isSuccess && <span className="text-sm text-green-700">Saved.</span>}
      </div>
      {save.isError && <ErrorNote error={save.error} />}
    </form>
  );
}
