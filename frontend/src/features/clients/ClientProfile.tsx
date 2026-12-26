"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge, Empty, ErrorNote, Loading } from "@/features/builder/ui";
import { CLIENT_TONE } from "@/features/clients/ClientsPage";
import {
  addFeedback,
  addNote,
  addPayment,
  caseStudy,
  createInvoice,
  createProject,
  createRenewal,
  createTicket,
  getClient,
  getTimeline,
  listFeedback,
  listInvoices,
  listProjects,
  listRenewals,
  listTickets,
  revertClient,
  summarize,
  updateFeedback,
  type ClientDetail,
} from "@/features/clients/clients-client";
import { Onboarding } from "@/features/clients/Onboarding";
import { TicketRow } from "@/features/clients/SupportPage";
import { useCan } from "@/lib/permissions";
import { cn } from "@/lib/utils";

const TABS = [
  "timeline",
  "onboarding",
  "projects",
  "feedback",
  "billing",
  "support",
  "summary",
] as const;
type Tab = (typeof TABS)[number];

function useInvalidate(clientId: string) {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["client", clientId] });
}

function Timeline({ client, canEdit }: { client: ClientDetail; canEdit: boolean }) {
  const invalidate = useInvalidate(client.id);
  const items = useQuery({
    queryKey: ["client", client.id, "timeline"],
    queryFn: () => getTimeline(client.id),
  });
  const [note, setNote] = useState("");
  const save = useMutation({
    mutationFn: () => addNote(client.id, note.trim()),
    onSuccess: async () => {
      setNote("");
      await invalidate();
    },
  });
  return (
    <div className="space-y-4">
      {canEdit && !client.reverted_at && (
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (note.trim()) save.mutate();
          }}
        >
          <Input
            aria-label="Add a note"
            placeholder="Add a note to the relationship history"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <Button size="sm" type="submit" disabled={save.isPending}>
            Add
          </Button>
        </form>
      )}
      {items.isPending && <Loading label="Loading timeline" />}
      {items.isError && <ErrorNote error={items.error} />}
      <ol className="space-y-2">
        {items.data?.map((item) => (
          <li key={`${item.kind}-${item.ref_id}-${item.at}`} className="flex gap-3 text-sm">
            <span className="w-28 shrink-0 text-xs text-muted-foreground">
              {new Date(item.at).toLocaleDateString()}
            </span>
            <Badge tone={item.kind.startsWith("history") ? "blue" : "muted"}>
              {item.kind.replace("history.", "")}
            </Badge>
            <span>{item.title}</span>
          </li>
        ))}
      </ol>
    </div>
  );
}

function Projects({ client, canEdit }: { client: ClientDetail; canEdit: boolean }) {
  const invalidate = useInvalidate(client.id);
  const projects = useQuery({
    queryKey: ["client", client.id, "projects"],
    queryFn: () => listProjects(client.id),
  });
  const [name, setName] = useState("");
  const create = useMutation({
    mutationFn: (fromProposal: boolean) =>
      createProject(
        client.id,
        fromProposal && client.proposal_id
          ? { proposal_id: client.proposal_id }
          : { name: name.trim() },
      ),
    onSuccess: async () => {
      setName("");
      await invalidate();
    },
  });
  return (
    <div className="space-y-4">
      {canEdit && !client.reverted_at && (
        <div className="flex flex-wrap gap-2">
          {client.proposal_id && (
            <Button size="sm" onClick={() => create.mutate(true)} disabled={create.isPending}>
              Start a project from the proposal
            </Button>
          )}
          <Input
            aria-label="Project name"
            placeholder="Or name a project"
            className="w-64"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <Button
            size="sm"
            variant="outline"
            disabled={!name.trim() || create.isPending}
            onClick={() => create.mutate(false)}
          >
            Add project
          </Button>
        </div>
      )}
      {create.isError && <ErrorNote error={create.error} />}
      {projects.data?.length === 0 && <Empty>No projects yet.</Empty>}
      <ul className="space-y-2">
        {projects.data?.map((p) => (
          <li
            key={p.id}
            className="flex items-center justify-between rounded-lg border p-3 text-sm"
          >
            <Link href={`/projects/${p.id}`} className="font-medium hover:underline">
              {p.name}
            </Link>
            <span className="text-xs text-muted-foreground">
              {p.status}
              {p.estimate_days !== null && ` · estimate ${p.estimate_days} days`}
              {p.actual_days !== null && ` · actual ${p.actual_days} days`}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function FeedbackTab({ client, canEdit }: { client: ClientDetail; canEdit: boolean }) {
  const invalidate = useInvalidate(client.id);
  const rows = useQuery({
    queryKey: ["client", client.id, "feedback"],
    queryFn: () => listFeedback(client.id),
  });
  const [form, setForm] = useState({
    kind: "client",
    body: "",
    author_name: "",
    verified: false,
    publish_permitted: false,
    publish_scope: "case_study",
    permission_date: "",
    permission_by: "",
  });
  const [study, setStudy] = useState<string | null>(null);
  const [studyError, setStudyError] = useState<unknown>(null);
  const save = useMutation({
    mutationFn: () =>
      addFeedback(client.id, {
        kind: form.kind,
        body: form.body.trim(),
        author_name: form.author_name.trim() || null,
        verified: form.verified,
        publish_permitted: form.publish_permitted,
        publish_scope: form.publish_permitted ? form.publish_scope : null,
        permission_date: form.permission_date || null,
        permission_by: form.permission_by.trim() || null,
      }),
    onSuccess: async () => {
      setForm({ ...form, body: "", author_name: "", publish_permitted: false });
      await invalidate();
    },
  });
  const withdraw = useMutation({
    mutationFn: (id: string) => updateFeedback(client.id, id, { withdraw_permission: true }),
    onSuccess: invalidate,
  });
  const set = (key: string, value: string | boolean) => setForm({ ...form, [key]: value });

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        Client feedback is what they said; internal assessments are your own notes and never leave
        ClientOS. A testimonial is exported only with recorded permission: who gave it, when, and
        for which use.
      </p>
      <div className="flex gap-2">
        <Button
          size="sm"
          variant="outline"
          onClick={async () => {
            setStudy(null);
            setStudyError(null);
            try {
              setStudy((await caseStudy(client.id)).markdown);
            } catch (e) {
              setStudyError(e);
            }
          }}
        >
          Export case study
        </Button>
      </div>
      {studyError !== null && <ErrorNote error={studyError} />}
      {study && <pre className="whitespace-pre-wrap rounded-md border p-3 text-xs">{study}</pre>}
      <ul className="space-y-2">
        {rows.data?.map((f) => (
          <li key={f.id} className="space-y-1 rounded-lg border p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2">
              <Badge tone={f.kind === "internal" ? "muted" : "blue"}>{f.kind}</Badge>
              {f.verified && <Badge tone="green">verified</Badge>}
              {f.publish_permitted && !f.permission_withdrawn_at && (
                <Badge tone="green">may publish ({f.publish_scope})</Badge>
              )}
              {f.permission_withdrawn_at && <Badge tone="red">permission withdrawn</Badge>}
              {f.rating && <span className="text-xs">{f.rating}/5</span>}
            </div>
            <p className="whitespace-pre-wrap">{f.body}</p>
            {f.author_name && <p className="text-xs text-muted-foreground">{f.author_name}</p>}
            {canEdit && f.publish_permitted && !f.permission_withdrawn_at && (
              <Button size="sm" variant="ghost" onClick={() => withdraw.mutate(f.id)}>
                Withdraw permission
              </Button>
            )}
          </li>
        ))}
      </ul>
      {canEdit && !client.reverted_at && (
        <form
          className="space-y-2 rounded-lg border p-3 text-sm"
          aria-label="Add feedback"
          onSubmit={(e) => {
            e.preventDefault();
            if (form.body.trim()) save.mutate();
          }}
        >
          <select
            aria-label="Kind"
            className="h-8 rounded-md border bg-transparent px-2"
            value={form.kind}
            onChange={(e) => set("kind", e.target.value)}
          >
            <option value="client">What the client said</option>
            <option value="internal">Internal assessment</option>
          </select>
          <textarea
            aria-label="Feedback"
            className="min-h-20 w-full rounded-md border bg-transparent p-2"
            value={form.body}
            onChange={(e) => set("body", e.target.value)}
          />
          {form.kind === "client" && (
            <div className="grid gap-2 sm:grid-cols-2">
              <Input
                aria-label="Who said it"
                placeholder="Who said it"
                value={form.author_name}
                onChange={(e) => set("author_name", e.target.value)}
              />
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={form.verified}
                  onChange={(e) => set("verified", e.target.checked)}
                />
                I confirmed it came from the client
              </label>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={form.publish_permitted}
                  onChange={(e) => set("publish_permitted", e.target.checked)}
                />
                They gave permission to publish
              </label>
              {form.publish_permitted && (
                <>
                  <select
                    aria-label="Permitted use"
                    className="h-8 rounded-md border bg-transparent px-2"
                    value={form.publish_scope}
                    onChange={(e) => set("publish_scope", e.target.value)}
                  >
                    <option value="case_study">Case study</option>
                    <option value="website">Website</option>
                    <option value="proposal">Proposals</option>
                    <option value="any">Any use</option>
                  </select>
                  <Input
                    aria-label="Date of permission"
                    type="date"
                    value={form.permission_date}
                    onChange={(e) => set("permission_date", e.target.value)}
                  />
                  <Input
                    aria-label="Permission given by"
                    placeholder="Given by (and how)"
                    value={form.permission_by}
                    onChange={(e) => set("permission_by", e.target.value)}
                  />
                </>
              )}
            </div>
          )}
          <Button size="sm" type="submit" disabled={save.isPending}>
            Save feedback
          </Button>
          {save.isError && <ErrorNote error={save.error} />}
        </form>
      )}
    </div>
  );
}

function Billing({ client }: { client: ClientDetail }) {
  const invalidate = useInvalidate(client.id);
  const canManage = useCan("billing.manage");
  const invoices = useQuery({
    queryKey: ["client", client.id, "invoices"],
    queryFn: () => listInvoices(client.id),
  });
  const [form, setForm] = useState({ number: "", amount: "", due_on: "" });
  const create = useMutation({
    mutationFn: () =>
      createInvoice(client.id, {
        number: form.number.trim(),
        amount: form.amount,
        due_on: form.due_on || null,
        issue: true,
      }),
    onSuccess: async () => {
      setForm({ number: "", amount: "", due_on: "" });
      await invalidate();
    },
  });
  const pay = useMutation({
    mutationFn: (args: { id: string; amount: string }) =>
      addPayment(args.id, {
        amount: args.amount,
        paid_on: new Date().toISOString().slice(0, 10),
      }),
    onSuccess: invalidate,
  });
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        Recorded by hand; there is no payment gateway. You are reminded once when an invoice passes
        its due date unpaid.
      </p>
      {invoices.isError && <ErrorNote error={invoices.error} />}
      {invoices.data?.length === 0 && <Empty>No invoices yet.</Empty>}
      <ul className="space-y-2">
        {invoices.data?.map((i) => (
          <li
            key={i.id}
            className="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 text-sm"
          >
            <span className="font-medium">{i.number}</span>
            <span>
              {i.amount} {i.currency} · paid {i.paid}
              {i.due_on && ` · due ${i.due_on}`}
            </span>
            <span className="flex items-center gap-2">
              <Badge tone={i.overdue ? "red" : i.status === "paid" ? "green" : "muted"}>
                {i.overdue ? "overdue" : i.status}
              </Badge>
              {canManage && ["issued", "partly_paid"].includes(i.status) && (
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => {
                    const amount = window.prompt(`Amount received (${i.currency})`);
                    if (amount) pay.mutate({ id: i.id, amount });
                  }}
                >
                  Record payment
                </Button>
              )}
            </span>
          </li>
        ))}
      </ul>
      {pay.isError && <ErrorNote error={pay.error} />}
      {canManage && !client.reverted_at && (
        <form
          className="flex flex-wrap gap-2"
          aria-label="New invoice"
          onSubmit={(e) => {
            e.preventDefault();
            if (form.number.trim() && form.amount) create.mutate();
          }}
        >
          <Input
            aria-label="Invoice number"
            placeholder="Number"
            className="w-32"
            value={form.number}
            onChange={(e) => setForm({ ...form, number: e.target.value })}
          />
          <Input
            aria-label="Amount in INR"
            placeholder="Amount (INR)"
            inputMode="decimal"
            className="w-36"
            value={form.amount}
            onChange={(e) => setForm({ ...form, amount: e.target.value })}
          />
          <Input
            aria-label="Due on"
            type="date"
            className="w-40"
            value={form.due_on}
            onChange={(e) => setForm({ ...form, due_on: e.target.value })}
          />
          <Button size="sm" type="submit" disabled={create.isPending}>
            Issue invoice
          </Button>
          {create.isError && <ErrorNote error={create.error} />}
        </form>
      )}
    </div>
  );
}

function Support({ client, canEdit }: { client: ClientDetail; canEdit: boolean }) {
  const invalidate = useInvalidate(client.id);
  const tickets = useQuery({
    queryKey: ["client", client.id, "tickets"],
    queryFn: () => listTickets({ client_id: client.id }),
  });
  const renewals = useQuery({
    queryKey: ["client", client.id, "renewals"],
    queryFn: () => listRenewals(client.id),
  });
  const [title, setTitle] = useState("");
  const [renewal, setRenewal] = useState({ kind: "hosting", description: "", renews_on: "" });
  const open = useMutation({
    mutationFn: () => createTicket(client.id, { title: title.trim() }),
    onSuccess: async () => {
      setTitle("");
      await invalidate();
    },
  });
  const addRenewal = useMutation({
    mutationFn: () => createRenewal(client.id, renewal),
    onSuccess: async () => {
      setRenewal({ kind: "hosting", description: "", renews_on: "" });
      await invalidate();
    },
  });
  return (
    <div className="space-y-6">
      <section className="space-y-2">
        <h3 className="font-medium">Tickets</h3>
        {canEdit && !client.reverted_at && (
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (title.trim()) open.mutate();
            }}
          >
            <Input
              aria-label="Ticket title"
              placeholder="What is the problem?"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <Button size="sm" type="submit">
              Open ticket
            </Button>
          </form>
        )}
        {tickets.data?.length === 0 && <Empty>No tickets.</Empty>}
        <ul className="space-y-2">
          {tickets.data?.map((t) => (
            <TicketRow key={t.id} ticket={t} canEdit={canEdit} onChange={invalidate} />
          ))}
        </ul>
      </section>
      <section className="space-y-2">
        <h3 className="font-medium">Renewals</h3>
        <p className="text-sm text-muted-foreground">
          You are reminded two weeks before each renewal.
        </p>
        <ul className="space-y-1 text-sm">
          {renewals.data?.map((r) => (
            <li key={r.id}>
              {r.renews_on} · {r.kind} · {r.description}
            </li>
          ))}
        </ul>
        {canEdit && !client.reverted_at && (
          <form
            className="flex flex-wrap gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (renewal.description.trim() && renewal.renews_on) addRenewal.mutate();
            }}
          >
            <select
              aria-label="Renewal kind"
              className="h-9 rounded-md border bg-transparent px-2 text-sm"
              value={renewal.kind}
              onChange={(e) => setRenewal({ ...renewal, kind: e.target.value })}
            >
              {["hosting", "maintenance", "domain", "certificate", "license"].map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
            <Input
              aria-label="Renewal description"
              placeholder="Description"
              className="w-56"
              value={renewal.description}
              onChange={(e) => setRenewal({ ...renewal, description: e.target.value })}
            />
            <Input
              aria-label="Renews on"
              type="date"
              className="w-40"
              value={renewal.renews_on}
              onChange={(e) => setRenewal({ ...renewal, renews_on: e.target.value })}
            />
            <Button size="sm" type="submit">
              Add renewal
            </Button>
            {addRenewal.isError && <ErrorNote error={addRenewal.error} />}
          </form>
        )}
      </section>
    </div>
  );
}

function SummaryTab({ client, canEdit }: { client: ClientDetail; canEdit: boolean }) {
  const [question, setQuestion] = useState("");
  const run = useMutation({ mutationFn: () => summarize(client.id, question.trim() || undefined) });
  return (
    <div className="space-y-4">
      <p className="text-sm text-muted-foreground">
        The Client Success Agent reads this client&apos;s history only and cites every item it used.
        Its suggestions are ideas to consider, not facts, and nothing is sent.
      </p>
      {canEdit && (
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            run.mutate();
          }}
        >
          <Input
            aria-label="Question"
            placeholder="Where does the relationship stand? (optional question)"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
          />
          <Button size="sm" type="submit" disabled={run.isPending}>
            {run.isPending ? "Reading history..." : "Summarize"}
          </Button>
        </form>
      )}
      {run.isError && <ErrorNote error={run.error} />}
      {run.data && (
        <div className="space-y-3 text-sm">
          <p>{run.data.summary}</p>
          <div>
            <h4 className="font-medium">Based on</h4>
            <ul className="list-disc pl-5 text-xs text-muted-foreground">
              {run.data.citations.map((c) => (
                <li key={c.item_id}>
                  {c.when} ({c.kind}): {c.text}
                </li>
              ))}
            </ul>
          </div>
          {run.data.suggestions.length > 0 && (
            <div>
              <h4 className="font-medium">Ideas (hypotheses)</h4>
              <ul className="list-disc pl-5">
                {run.data.suggestions.map((s) => (
                  <li key={s.title}>
                    <span className="font-medium">{s.title}</span>: {s.rationale}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

/** 18B-18G: one client's story, projects, feedback, billing, support and summary. */
export function ClientProfile({ clientId }: { clientId: string }) {
  const [tab, setTab] = useState<Tab>("timeline");
  const canEdit = useCan("records.edit");
  const canBill = useCan("billing.view");
  const invalidate = useInvalidate(clientId);
  const client = useQuery({ queryKey: ["client", clientId], queryFn: () => getClient(clientId) });
  const revert = useMutation({
    mutationFn: (reason: string) => revertClient(clientId, reason),
    onSuccess: invalidate,
  });
  if (client.isPending) return <Loading label="Loading client" />;
  if (client.isError) return <ErrorNote error={client.error} />;
  const c = client.data;
  const tabs = TABS.filter((t) => t !== "billing" || canBill);
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <Link href="/clients" className="text-sm text-muted-foreground hover:underline">
          Clients
        </Link>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold">{c.name}</h1>
          <Badge tone={CLIENT_TONE[c.status] ?? "muted"}>{c.status}</Badge>
        </div>
        <p className="text-sm text-muted-foreground">
          Client since {new Date(c.converted_at).toLocaleDateString()} · {c.projects} projects ·{" "}
          {c.open_tickets} open tickets · {c.upcoming_renewals} upcoming renewals ·{" "}
          <Link href={`/organizations/${c.organization_id}`} className="underline">
            organization
          </Link>
        </p>
        {c.reverted_at && (
          <p className="text-sm text-red-600">Conversion reverted: {c.revert_reason}</p>
        )}
        <p className="text-sm">
          {c.contacts
            .map((p) => `${p.name ?? p.email ?? p.phone}${p.is_primary ? " (primary)" : ""}`)
            .join(", ")}
        </p>
        {canEdit && !c.reverted_at && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() => {
              const reason = window.prompt("Why undo this conversion? (the lead goes back)");
              if (reason && reason.trim().length >= 5) revert.mutate(reason.trim());
            }}
          >
            Undo conversion
          </Button>
        )}
        {revert.isError && <ErrorNote error={revert.error} />}
      </div>
      <div role="tablist" className="flex flex-wrap gap-1 border-b">
        {tabs.map((t) => (
          <button
            key={t}
            role="tab"
            aria-selected={tab === t}
            className={cn(
              "px-3 py-2 text-sm capitalize",
              tab === t ? "border-b-2 border-foreground font-medium" : "text-muted-foreground",
            )}
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </div>
      {tab === "timeline" && <Timeline client={c} canEdit={canEdit} />}
      {tab === "onboarding" && <Onboarding client={c} canEdit={canEdit} />}
      {tab === "projects" && <Projects client={c} canEdit={canEdit} />}
      {tab === "feedback" && <FeedbackTab client={c} canEdit={canEdit} />}
      {tab === "billing" && canBill && <Billing client={c} />}
      {tab === "support" && <Support client={c} canEdit={canEdit} />}
      {tab === "summary" && <SummaryTab client={c} canEdit={canEdit} />}
    </div>
  );
}
