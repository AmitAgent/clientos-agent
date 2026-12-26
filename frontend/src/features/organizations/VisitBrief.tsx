"use client";

import type { ReactNode } from "react";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { ErrorNote, Loading } from "@/features/builder/ui";
import { request } from "@/features/organizations/client";

interface BriefClaim {
  text: string;
  category: string;
  status: string;
  source_url: string | null;
}

interface VisitBrief {
  organization_id: string;
  name: string;
  address: string | null;
  city: string | null;
  state: string | null;
  phone: string | null;
  website: string | null;
  student_strength: number | null;
  student_strength_source: string | null;
  student_strength_verified_at: string | null;
  notes: string | null;
  lead_stage: string | null;
  do_not_contact: string[];
  contacts: {
    id: string;
    name: string | null;
    role: string | null;
    email: string | null;
    phone: string | null;
    is_decision_maker: boolean;
    source_url: string | null;
    verification_status: string;
    whatsapp_opt_in: boolean | null;
    do_not_contact: string[];
  }[];
  last_researched_at: string | null;
  facts: BriefClaim[];
  to_check: BriefClaim[];
  messages: { channel: string; direction: string; occurred_at: string; text: string }[];
  next_demo: { scheduled_at: string; mode: string; location: string | null } | null;
  product: string;
  product_status: string;
  offer: string[];
  do_not_offer: string[];
  questions: string[];
  demo_steps: string[];
}

const getVisitBrief = (id: string) => request<VisitBrief>(`/api/organizations/${id}/visit-brief`);

const day = (value: string) =>
  new Date(value).toLocaleDateString(undefined, { dateStyle: "medium" });

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="space-y-2 break-inside-avoid border-t pt-4">
      <h2 className="text-sm font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function Bullets({ items }: { items: string[] }) {
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm">
      {items.map((item) => (
        <li key={item}>{item}</li>
      ))}
    </ul>
  );
}

const Muted = ({ children }: { children: ReactNode }) => (
  <p className="text-sm text-muted-foreground">{children}</p>
);

function Claims({ items }: { items: BriefClaim[] }) {
  return (
    <ul className="list-disc space-y-1 pl-5 text-sm">
      {items.map((c, i) => (
        <li key={i}>
          {c.text}
          {c.source_url && (
            <span className="break-all text-xs text-muted-foreground"> ({c.source_url})</span>
          )}
        </li>
      ))}
    </ul>
  );
}

/** One page to read or print before visiting an institute. Read-only. */
export function VisitBriefPage({ id }: { id: string }) {
  const query = useQuery({ queryKey: ["visit-brief", id], queryFn: () => getVisitBrief(id) });
  if (query.isPending) return <Loading label="Loading visit brief" />;
  if (query.isError) return <ErrorNote error={query.error} />;
  const b = query.data;

  return (
    <article className="space-y-5">
      <div className="flex items-center justify-between gap-3 print:hidden">
        <Link
          href={`/organizations/${id}`}
          className="text-sm text-muted-foreground hover:underline"
        >
          Back to organization
        </Link>
        <Button size="sm" variant="outline" onClick={() => window.print()}>
          Print
        </Button>
      </div>

      <header className="space-y-1">
        <p className="text-xs text-muted-foreground">{b.product} visit brief</p>
        <h1 className="text-2xl font-semibold tracking-tight">{b.name}</h1>
        <p className="text-sm">
          {b.address || [b.city, b.state].filter(Boolean).join(", ") || "Address unknown"}
        </p>
        <p className="text-sm">{[b.phone, b.website].filter(Boolean).join(" · ")}</p>
      </header>

      {b.do_not_contact.length > 0 && (
        <div role="alert" className="rounded-md border border-red-600 p-3 text-red-700">
          <p className="text-sm font-semibold">Do not contact this organization</p>
          <Bullets items={b.do_not_contact} />
        </div>
      )}

      <Section title="At a glance">
        <ul className="space-y-1 text-sm">
          <li>
            Students:{" "}
            {b.student_strength === null
              ? "Unknown (ask, do not estimate)"
              : `${b.student_strength.toLocaleString()} (${b.student_strength_source}${
                  b.student_strength_verified_at
                    ? `, verified ${day(b.student_strength_verified_at)}`
                    : ", not verified"
                })`}
          </li>
          <li>Lead stage: {b.lead_stage?.replaceAll("_", " ") ?? "Not a lead yet"}</li>
          {b.next_demo && (
            <li>
              Next demo:{" "}
              {new Date(b.next_demo.scheduled_at).toLocaleString(undefined, {
                dateStyle: "medium",
                timeStyle: "short",
              })}{" "}
              ({[b.next_demo.mode, b.next_demo.location].filter(Boolean).join(", ")})
            </li>
          )}
          {b.notes && <li className="whitespace-pre-wrap">Notes: {b.notes}</li>}
        </ul>
      </Section>

      <Section title="People">
        {b.contacts.length === 0 && <Muted>No contacts recorded. Ask who to speak to.</Muted>}
        <ul className="space-y-2 text-sm">
          {b.contacts.map((c) => (
            <li key={c.id}>
              <span className="font-medium">{c.name ?? "Name unknown"}</span>
              {c.role && `, ${c.role}`}
              {c.is_decision_maker && " (decision maker)"}
              <div>{[c.phone, c.email].filter(Boolean).join(" · ")}</div>
              {c.verification_status === "needs_check" && (
                <p className="font-medium">Not verified: ask if this is theirs.</p>
              )}
              {c.source_url && (
                <p className="break-all text-xs text-muted-foreground">
                  Source: {c.source_url}
                  {c.verification_status === "verified" && " (verified by a person)"}
                  {c.verification_status === "found" && " (not yet verified by a person)"}
                </p>
              )}
              {c.do_not_contact.map((warning) => (
                <p key={warning} className="font-medium text-red-700">
                  {warning}
                </p>
              ))}
            </li>
          ))}
        </ul>
      </Section>

      <Section title="Known, with a source or confirmed">
        {b.facts.length > 0 ? (
          <Claims items={b.facts} />
        ) : (
          <Muted>
            {b.last_researched_at
              ? "No public evidence found. That does not mean they use no software."
              : "Not researched yet."}
          </Muted>
        )}
      </Section>

      {b.to_check.length > 0 && (
        <Section title="Not verified: check, do not state as fact">
          <Claims items={b.to_check} />
        </Section>
      )}

      <Section title="Recent messages">
        {b.messages.length === 0 && <Muted>No messages yet.</Muted>}
        <ul className="space-y-1 text-sm">
          {b.messages.map((m, i) => (
            <li key={i}>
              <span className="text-muted-foreground">
                {day(m.occurred_at)}, {m.channel}, {m.direction === "inbound" ? "from them" : "us"}:
              </span>{" "}
              {m.text}
            </li>
          ))}
        </ul>
      </Section>

      <Section title="Questions to ask">
        <ol className="list-decimal space-y-3 pl-5 text-sm">
          {b.questions.map((question) => (
            <li key={question} className="print:pb-3">
              {question}
            </li>
          ))}
        </ol>
      </Section>

      <Section title="Demonstration plan">
        <ol className="list-decimal space-y-1 pl-5 text-sm">
          {b.demo_steps.map((step) => (
            <li key={step}>{step}</li>
          ))}
        </ol>
      </Section>

      <Section title={`What ${b.product} can do`}>
        <p className="text-sm font-medium">{b.product_status}</p>
        <Bullets items={b.offer} />
      </Section>

      <Section title="Do not promise">
        <Bullets items={b.do_not_offer} />
      </Section>
    </article>
  );
}
