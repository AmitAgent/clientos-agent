"use client";

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { textareaClass } from "@/components/ui/field";
import { Badge, ErrorNote, Loading, type Tone } from "@/features/builder/ui";
import {
  demoIcsUrl,
  listDemos,
  scheduleDemo,
  updateDemo,
  type Demo,
  type DemoMode,
  type DemoStatus,
} from "@/features/intervention/intervention-client";

const selectClass = "h-9 rounded-md border border-input bg-background px-2 text-sm";
const MODES: Record<DemoMode, string> = {
  online: "Online",
  in_person: "In person",
  phone: "Phone",
};
const STATUS: Record<DemoStatus, [string, Tone]> = {
  scheduled: ["Scheduled", "green"],
  completed: ["Completed", "blue"],
  cancelled: ["Cancelled", "muted"],
  no_show: ["No-show", "red"],
};

type ContactOption = { id: string; name: string | null; role?: string | null };

/** Demos (12G): the organization's demos with a calendar file each, and a form to schedule one.
 * Scheduling moves the lead to Demo scheduled, resolves the intervention it came from and sets a
 * reminder for the owner. */
export function DemoPanel({
  organizationId,
  interventionId,
  contacts = [],
  readOnly,
  onScheduled,
}: {
  organizationId: string;
  interventionId?: string;
  contacts?: ContactOption[];
  readOnly?: boolean;
  onScheduled?: () => unknown;
}) {
  const queryClient = useQueryClient();
  const demos = useQuery({
    queryKey: ["demos", organizationId],
    queryFn: () => listDemos(organizationId),
  });
  const [open, setOpen] = useState(false);
  const refresh = async () => {
    await Promise.all(
      ["demos", "leads", "lead", "lead-timeline", "org-lead", "notifications"].map((key) =>
        queryClient.invalidateQueries({ queryKey: [key] }),
      ),
    );
    await onScheduled?.();
  };

  return (
    <section className="space-y-2" aria-label="Demos">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-medium">Demos</h3>
        {!readOnly && !open && (
          <Button size="sm" variant="outline" onClick={() => setOpen(true)}>
            Schedule a demo
          </Button>
        )}
      </div>
      {demos.isPending && <Loading label="Loading demos" />}
      {demos.isError && <ErrorNote error={demos.error} />}
      {demos.data?.length === 0 && !open && (
        <p className="text-sm text-muted-foreground">No demo yet.</p>
      )}
      <ul className="space-y-2">
        {demos.data?.map((demo) => (
          <DemoRow key={demo.id} demo={demo} readOnly={readOnly} onChange={refresh} />
        ))}
      </ul>
      {open && (
        <DemoForm
          organizationId={organizationId}
          interventionId={interventionId}
          contacts={contacts}
          onCancel={() => setOpen(false)}
          onDone={async () => {
            setOpen(false);
            await refresh();
          }}
        />
      )}
    </section>
  );
}

function DemoRow({
  demo,
  readOnly,
  onChange,
}: {
  demo: Demo;
  readOnly?: boolean;
  onChange: () => unknown;
}) {
  const change = useMutation({
    mutationFn: (status: DemoStatus) => updateDemo(demo.id, { status }),
    onSuccess: onChange,
  });
  const [text, tone] = STATUS[demo.status];
  return (
    <li className="space-y-1 rounded-md border p-2 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone={tone}>{text}</Badge>
        <span className="font-medium">{new Date(demo.scheduled_at).toLocaleString()}</span>
        <span className="text-muted-foreground">
          {demo.duration_minutes} min · {MODES[demo.mode]}
          {demo.location ? ` · ${demo.location}` : ""}
        </span>
      </div>
      {demo.notes && <p className="whitespace-pre-wrap text-muted-foreground">{demo.notes}</p>}
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="ghost" asChild>
          <a href={demoIcsUrl(demo.id)} download>
            Add to calendar (.ics)
          </a>
        </Button>
        {!readOnly && demo.status === "scheduled" && (
          <>
            <Button size="sm" variant="ghost" onClick={() => change.mutate("completed")}>
              Mark done
            </Button>
            <Button size="sm" variant="ghost" onClick={() => change.mutate("no_show")}>
              No-show
            </Button>
            <Button size="sm" variant="ghost" onClick={() => change.mutate("cancelled")}>
              Cancel
            </Button>
          </>
        )}
      </div>
      {change.isError && <ErrorNote error={change.error} />}
    </li>
  );
}

function defaultTime() {
  const when = new Date(Date.now() + 2 * 24 * 3600 * 1000);
  when.setHours(11, 0, 0, 0);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${when.getFullYear()}-${pad(when.getMonth() + 1)}-${pad(when.getDate())}T11:00`;
}

function DemoForm({
  organizationId,
  interventionId,
  contacts,
  onCancel,
  onDone,
}: {
  organizationId: string;
  interventionId?: string;
  contacts: ContactOption[];
  onCancel: () => void;
  onDone: () => unknown;
}) {
  const [when, setWhen] = useState(defaultTime);
  const [duration, setDuration] = useState("30");
  const [mode, setMode] = useState<DemoMode>("online");
  const [location, setLocation] = useState("");
  const [notes, setNotes] = useState("");
  const [contact, setContact] = useState(contacts[0]?.id ?? "");
  const save = useMutation({
    mutationFn: () =>
      scheduleDemo(organizationId, {
        scheduled_at: new Date(when).toISOString(),
        duration_minutes: Number(duration),
        mode,
        location: location.trim() || null,
        notes: notes.trim() || null,
        contact_id: contact || null,
        intervention_id: interventionId ?? null,
      }),
    onSuccess: onDone,
  });
  const id = `demo-${organizationId}`;
  return (
    <form
      className="space-y-3 rounded-md border p-3"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="space-y-1 text-sm" htmlFor={`${id}-when`}>
          <span className="block">When (your time)</span>
          <Input
            id={`${id}-when`}
            type="datetime-local"
            required
            value={when}
            onChange={(event) => setWhen(event.target.value)}
          />
        </label>
        <label className="space-y-1 text-sm" htmlFor={`${id}-duration`}>
          <span className="block">Minutes</span>
          <Input
            id={`${id}-duration`}
            type="number"
            min={10}
            max={480}
            step={5}
            value={duration}
            onChange={(event) => setDuration(event.target.value)}
          />
        </label>
        <label className="space-y-1 text-sm" htmlFor={`${id}-mode`}>
          <span className="block">How</span>
          <select
            id={`${id}-mode`}
            className={selectClass}
            value={mode}
            onChange={(event) => setMode(event.target.value as DemoMode)}
          >
            {Object.entries(MODES).map(([value, text]) => (
              <option key={value} value={value}>
                {text}
              </option>
            ))}
          </select>
        </label>
        {contacts.length > 0 && (
          <label className="space-y-1 text-sm" htmlFor={`${id}-contact`}>
            <span className="block">With</span>
            <select
              id={`${id}-contact`}
              className={selectClass}
              value={contact}
              onChange={(event) => setContact(event.target.value)}
            >
              <option value="">Nobody in particular</option>
              {contacts.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.name ?? "Unnamed"}
                  {c.role ? `, ${c.role}` : ""}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      <label className="block space-y-1 text-sm" htmlFor={`${id}-location`}>
        <span className="block">Where (link, address or number)</span>
        <Input
          id={`${id}-location`}
          value={location}
          onChange={(event) => setLocation(event.target.value)}
        />
      </label>
      <label className="block space-y-1 text-sm" htmlFor={`${id}-notes`}>
        <span className="block">Notes</span>
        <textarea
          id={`${id}-notes`}
          className={textareaClass}
          rows={2}
          value={notes}
          onChange={(event) => setNotes(event.target.value)}
        />
      </label>
      <div className="flex gap-2">
        <Button type="submit" size="sm" disabled={save.isPending}>
          Schedule
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
      {save.isError && <ErrorNote error={save.error} />}
    </form>
  );
}
