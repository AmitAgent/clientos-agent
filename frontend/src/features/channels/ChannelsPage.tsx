"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge, Empty, ErrorNote, Loading, type Tone } from "@/features/builder/ui";
import {
  assignUnmatched,
  CHANNEL_NAMES,
  createSmsTemplate,
  listSmsTemplates,
  listUnmatched,
  updateSmsTemplate,
  type SmsTemplate,
  type UnmatchedInbound,
} from "@/features/channels/channels-client";
import { useCan } from "@/lib/permissions";

const STATUS_TONE: Record<string, Tone> = {
  registered: "green",
  pending: "muted",
  rejected: "red",
};

function TemplateRow({ template, canEdit }: { template: SmsTemplate; canEdit: boolean }) {
  const queryClient = useQueryClient();
  const [dltId, setDltId] = useState(template.dlt_template_id ?? "");
  const save = useMutation({
    mutationFn: (status: SmsTemplate["status"]) =>
      updateSmsTemplate(template.id, { status, dlt_template_id: dltId.trim() || null }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["sms-templates"] }),
  });
  return (
    <li className="space-y-2 rounded-lg border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{template.name}</span>
        <Badge tone={STATUS_TONE[template.status] ?? "muted"}>{template.status}</Badge>
        <span className="text-xs text-muted-foreground">{template.category}</span>
      </div>
      <p className="whitespace-pre-wrap font-mono text-xs">{template.body}</p>
      {canEdit && (
        <div className="flex flex-wrap items-center gap-2">
          <Input
            aria-label={`DLT template id for ${template.name}`}
            placeholder="DLT template id"
            className="h-8 w-56"
            value={dltId}
            onChange={(e) => setDltId(e.target.value)}
          />
          <Button size="sm" variant="outline" onClick={() => save.mutate("registered")}>
            Mark registered
          </Button>
          <Button size="sm" variant="ghost" onClick={() => save.mutate("rejected")}>
            Rejected
          </Button>
        </div>
      )}
      {save.isError && <ErrorNote error={save.error} />}
    </li>
  );
}

function SmsTemplates() {
  const queryClient = useQueryClient();
  const canEdit = useCan("outreach.approve");
  const templates = useQuery({ queryKey: ["sms-templates"], queryFn: listSmsTemplates });
  const [name, setName] = useState("");
  const [body, setBody] = useState("");
  const create = useMutation({
    mutationFn: () => createSmsTemplate({ name: name.trim(), body: body.trim() }),
    onSuccess: async () => {
      setName("");
      setBody("");
      await queryClient.invalidateQueries({ queryKey: ["sms-templates"] });
    },
  });

  return (
    <section className="space-y-3" aria-labelledby="sms-heading">
      <h2 id="sms-heading" className="text-lg font-medium">
        SMS templates (DLT)
      </h2>
      <p className="text-sm text-muted-foreground">
        Indian commercial SMS must match a template registered on your operator&apos;s DLT portal.
        Write it here with <code>{"{#var#}"}</code> for each part that changes (at most 30
        characters), register the same text on the portal, then record the id it gives. A message
        that matches no registered template is never sent.
      </p>
      {templates.isPending && <Loading label="Loading SMS templates" />}
      {templates.isError && <ErrorNote error={templates.error} />}
      {templates.data?.length === 0 && <Empty>No SMS templates yet.</Empty>}
      <ul className="space-y-2">
        {templates.data?.map((t) => (
          <TemplateRow key={t.id} template={t} canEdit={canEdit} />
        ))}
      </ul>
      {canEdit && (
        <form
          className="space-y-2 rounded-lg border p-3"
          aria-label="Add an SMS template"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim() && body.trim()) create.mutate();
          }}
        >
          <Input
            aria-label="Template name"
            placeholder="Name, for example fee_receipts"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <textarea
            aria-label="Template text"
            className="min-h-20 w-full rounded-md border bg-transparent p-2 text-sm"
            placeholder="Dear {#var#}, {#var#} can send fee receipts to parents. Reply STOP to opt out."
            value={body}
            onChange={(e) => setBody(e.target.value)}
          />
          <Button size="sm" type="submit" disabled={create.isPending}>
            Add template
          </Button>
          {create.isError && <ErrorNote error={create.error} />}
        </form>
      )}
    </section>
  );
}

function UnmatchedRow({ row, canEdit }: { row: UnmatchedInbound; canEdit: boolean }) {
  const queryClient = useQueryClient();
  const [contactId, setContactId] = useState("");
  const assign = useMutation({
    mutationFn: () => assignUnmatched(row.id, contactId.trim()),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["unmatched-inbound"] }),
  });
  return (
    <li className="space-y-2 rounded-lg border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Badge tone="blue">{CHANNEL_NAMES[row.channel] ?? row.channel}</Badge>
        <span className="font-mono text-xs">{row.sender}</span>
        <span className="text-xs text-muted-foreground">
          {new Date(row.received_at).toLocaleString()}
        </span>
        {row.stop_request && <Badge tone="red">stop request</Badge>}
      </div>
      <p className="whitespace-pre-wrap">{row.body || "(no text)"}</p>
      {canEdit && (
        <form
          className="flex flex-wrap items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (contactId.trim()) assign.mutate();
          }}
        >
          <Input
            aria-label="Contact id"
            placeholder="Contact id (from the organization's Contacts tab)"
            className="h-8 w-80"
            value={contactId}
            onChange={(e) => setContactId(e.target.value)}
          />
          <Button size="sm" type="submit" disabled={assign.isPending}>
            Assign to contact
          </Button>
        </form>
      )}
      {assign.isError && <ErrorNote error={assign.error} />}
    </li>
  );
}

function Unmatched() {
  const canEdit = useCan("outreach.edit");
  const rows = useQuery({ queryKey: ["unmatched-inbound"], queryFn: listUnmatched });
  return (
    <section className="space-y-3" aria-labelledby="unmatched-heading">
      <h2 id="unmatched-heading" className="text-lg font-medium">
        Messages from unknown senders
      </h2>
      <p className="text-sm text-muted-foreground">
        SMS, Messenger and Instagram messages from a number or account no contact has. Assigning one
        puts it in that contact&apos;s conversation; for Messenger and Instagram their next messages
        then match on their own.
      </p>
      {rows.isPending && <Loading label="Loading messages" />}
      {rows.isError && <ErrorNote error={rows.error} />}
      {rows.data?.length === 0 && <Empty>Nothing waiting.</Empty>}
      <ul className="space-y-2">
        {rows.data?.map((row) => (
          <UnmatchedRow key={row.id} row={row} canEdit={canEdit} />
        ))}
      </ul>
    </section>
  );
}

export function ChannelsPage() {
  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-semibold">Channels</h1>
        <Link href="/communications" className="text-sm underline">
          Back to the inbox
        </Link>
      </div>
      <p className="text-sm text-muted-foreground">
        Website forms and LinkedIn messages are never sent automatically: approved drafts become
        tasks for you to send by hand. Paste the answers you get from a contact&apos;s card
        (Organizations, Contacts, Paste a reply).
      </p>
      <Unmatched />
      <SmsTemplates />
    </div>
  );
}
