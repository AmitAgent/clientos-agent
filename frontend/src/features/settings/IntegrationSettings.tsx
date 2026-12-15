"use client";

/** Integrations (14B): each integration's status and its last test, a test button where a cheap
 * test exists, and a test email to the owner. Secret values never reach the browser; only
 * whether each one is set. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Badge, ErrorNote, Loading } from "@/features/builder/ui";
import {
  listIntegrations,
  sendTestEmail,
  testIntegration,
  type Integration,
  type TestResult,
} from "@/features/settings/settings-client";
import { useCan } from "@/lib/permissions";

const when = (iso: string) => new Date(iso).toLocaleString();

function Detail({ name, value }: { name: string; value: unknown }) {
  if (name === "channels" && Array.isArray(value)) {
    if (value.length === 0) return <li>No channels set up</li>;
    return (
      <>
        {value.map((c: Record<string, string>, i) => (
          <li key={i}>
            {c.provider} · {c.status}
            {c.sender_address ? ` · ${c.sender_address}` : ""}
          </li>
        ))}
      </>
    );
  }
  const label = name.replaceAll("_", " ");
  const shown = typeof value === "boolean" ? (value ? "yes" : "no") : String(value ?? "–");
  return (
    <li>
      {label}: {shown}
    </li>
  );
}

function LastTest({ result }: { result: TestResult | null }) {
  if (!result) return <p className="text-xs text-muted-foreground">Not tested yet.</p>;
  return (
    <p
      className={
        result.ok
          ? "text-xs text-emerald-700 dark:text-emerald-400"
          : "text-xs text-red-700 dark:text-red-400"
      }
    >
      {result.ok ? "Passed" : "Failed"} {when(result.at)}: {result.message}
    </p>
  );
}

function Row({ item }: { item: Integration }) {
  const canManage = useCan("settings.manage");
  const queryClient = useQueryClient();
  const test = useMutation({
    mutationFn: () => (item.key === "email" ? sendTestEmail() : testIntegration(item.key)),
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["integrations"] }),
  });
  const testable = item.testable || item.key === "email";
  return (
    <li className="space-y-1 border-b py-3 last:border-0">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">{item.name}</span>
        <Badge tone={item.configured ? "green" : "amber"}>
          {item.configured ? "Configured" : "Not configured"}
        </Badge>
        {item.provider ? (
          <span className="text-xs text-muted-foreground">{item.provider}</span>
        ) : null}
        {testable && canManage ? (
          <Button
            size="sm"
            variant="outline"
            className="ml-auto"
            disabled={test.isPending}
            onClick={() => test.mutate()}
          >
            {test.isPending ? "Testing…" : item.key === "email" ? "Send me a test email" : "Test"}
          </Button>
        ) : null}
      </div>
      <ul className="text-xs text-muted-foreground">
        {Object.entries(item.details).map(([name, value]) => (
          <Detail key={name} name={name} value={value} />
        ))}
      </ul>
      <LastTest result={item.last_test} />
      {test.isError ? <ErrorNote error={test.error} /> : null}
    </li>
  );
}

export function IntegrationSettings() {
  const query = useQuery({ queryKey: ["integrations"], queryFn: listIntegrations });
  return (
    <section className="mx-auto max-w-3xl space-y-2">
      <h2 className="text-lg font-semibold">Integrations</h2>
      <p className="text-sm text-muted-foreground">
        Keys and passwords are set in the server environment and never shown here. Tests that would
        cost money (a web search, a place search) only check the set-up.
      </p>
      {query.isPending ? <Loading label="Loading integrations" /> : null}
      {query.isError ? <ErrorNote error={query.error} /> : null}
      {query.data ? (
        <ul className="rounded-lg border px-4">
          {query.data.items.map((item) => (
            <Row key={item.key} item={item} />
          ))}
        </ul>
      ) : null}
    </section>
  );
}
