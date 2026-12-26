"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";

import { Input } from "@/components/ui/input";
import { BuilderPanel } from "@/features/builder/BuilderPanel";
import { ErrorNote } from "@/features/builder/ui";
import { listOrganizations } from "@/features/organizations/api";
import { getOrganization } from "@/features/organizations/client";
import { cn } from "@/lib/utils";

/** AI Software Builder (6N): pick an organization, then walk it through the builder stages. */
export function BuilderPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const orgId = searchParams.get("org");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");

  useEffect(() => {
    const timer = setTimeout(() => setQ(search), 300);
    return () => clearTimeout(timer);
  }, [search]);

  const organizations = useQuery({
    queryKey: ["builder-org-picker", q],
    queryFn: ({ signal }) =>
      listOrganizations(
        { q, state: "", industry: "", source: "", strength: "", sort: "name_asc", page: 1 },
        signal,
      ),
  });
  const selected = useQuery({
    queryKey: ["organization", orgId],
    queryFn: () => getOrganization(orgId as string),
    enabled: orgId !== null,
  });

  const choose = (id: string) => router.replace(`/builder?org=${id}`);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">AI Software Builder</h1>
        <p className="text-sm text-muted-foreground">
          Workflows, inefficiencies, opportunities, a blueprint, an automation design, an impact
          estimate and a proposal, one reviewable stage at a time.
        </p>
      </div>
      <div className="grid gap-6 lg:grid-cols-[16rem_1fr]">
        <aside className="space-y-2" aria-label="Organizations">
          <label htmlFor="builder-org-search" className="text-sm font-medium">
            Organization
          </label>
          <Input
            id="builder-org-search"
            placeholder="Search by name"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
          />
          {organizations.isError && <ErrorNote error={organizations.error} />}
          <ul className="max-h-[60vh] space-y-1 overflow-y-auto">
            {(organizations.data?.items ?? []).map((org) => (
              <li key={org.id}>
                <button
                  type="button"
                  onClick={() => choose(org.id)}
                  aria-current={org.id === orgId}
                  className={cn(
                    "w-full rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent",
                    org.id === orgId && "bg-accent font-medium",
                  )}
                >
                  {org.name}
                  {org.city && (
                    <span className="block text-xs text-muted-foreground">{org.city}</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        </aside>
        <main>
          {orgId === null ? (
            <div className="rounded-lg border border-dashed p-12 text-center text-sm text-muted-foreground">
              Choose an organization. It needs research first (its Research tab).
            </div>
          ) : (
            <div className="space-y-4">
              {selected.data && (
                <div className="flex flex-wrap items-baseline gap-3">
                  <h2 className="text-xl font-semibold">{selected.data.name}</h2>
                  <Link
                    href={`/organizations/${orgId}?tab=research`}
                    className="text-sm text-muted-foreground underline"
                  >
                    Research
                  </Link>
                </div>
              )}
              {selected.isError && <ErrorNote error={selected.error} />}
              <BuilderPanel
                key={orgId}
                orgId={orgId}
                readOnly={selected.data?.merged_into_id != null}
              />
            </div>
          )}
        </main>
      </div>
    </div>
  );
}
