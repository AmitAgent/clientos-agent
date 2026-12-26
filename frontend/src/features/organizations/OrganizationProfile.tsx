"use client";

import { useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { PipelinePanel } from "@/features/agents/PipelinePanel";
import { BuilderPanel } from "@/features/builder/BuilderPanel";
import { ConversationsTab } from "@/features/communications/ConversationsTab";
import { LeadTab } from "@/features/leads/LeadTab";
import { ContactsTab } from "@/features/organizations/ContactsTab";
import { DuplicatesPanel, MergedBanner, MergeHistory } from "@/features/organizations/MergePanel";
import { OrganizationForm } from "@/features/organizations/OrganizationForm";
import {
  ApiRequestError,
  archiveOrganization,
  getOrganization,
  unarchiveOrganization,
} from "@/features/organizations/client";
import { useProduct } from "@/features/organizations/useProduct";
import { ResearchTab } from "@/features/research/ResearchTab";
import { cn } from "@/lib/utils";

const TABS = [
  { id: "overview", label: "Overview" },
  { id: "contacts", label: "Contacts" },
  { id: "research", label: "Research" },
  { id: "solutions", label: "Solutions" },
  { id: "communications", label: "Communications" },
  { id: "lead", label: "Lead" },
] as const;

type TabId = (typeof TABS)[number]["id"];

export function OrganizationProfile({ id }: { id: string }) {
  const queryClient = useQueryClient();
  const searchParams = useSearchParams();
  const requested = searchParams.get("tab");
  const [tab, setTab] = useState<TabId>(
    TABS.some((t) => t.id === requested) ? (requested as TabId) : "overview",
  );
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const query = useQuery({
    queryKey: ["organization", id],
    queryFn: () => getOrganization(id),
    retry: (count, error) => !(error instanceof ApiRequestError && error.status < 500) && count < 1,
  });

  // Solutions is the custom software builder: a prospect for an existing product has no such tab.
  const { product, loading: productLoading } = useProduct(id);
  const tabs = TABS.filter((t) => t.id !== "solutions" || (!product && !productLoading));

  function selectTab(next: TabId) {
    setTab(next);
    window.history.replaceState(
      null,
      "",
      next === "overview" ? `/organizations/${id}` : `?tab=${next}`,
    );
  }

  async function toggleArchive(archived: boolean) {
    setBusy(true);
    setActionError(null);
    try {
      const updated = archived ? await unarchiveOrganization(id) : await archiveOrganization(id);
      queryClient.setQueryData(["organization", id], updated);
      await queryClient.invalidateQueries({ queryKey: ["organizations"] });
    } catch (error) {
      setActionError(error instanceof Error ? error.message : "Action failed.");
    } finally {
      setBusy(false);
    }
  }

  if (query.isPending) {
    return (
      <div
        className="h-40 animate-pulse rounded-lg bg-muted"
        role="status"
        aria-label="Loading organization"
      />
    );
  }

  if (query.isError) {
    const notFound =
      query.error instanceof ApiRequestError &&
      (query.error.status === 404 || query.error.status === 422);
    return (
      <div role="alert" className="rounded-lg border p-8 text-center">
        <p className="font-medium">
          {notFound ? "Organization not found" : "Could not load organization"}
        </p>
        <p className="mt-1 text-sm text-muted-foreground">
          {notFound ? "It may have been removed." : query.error.message}
        </p>
        <div className="mt-4 flex justify-center gap-2">
          {!notFound && (
            <Button variant="outline" size="sm" onClick={() => void query.refetch()}>
              Try again
            </Button>
          )}
          <Link
            href="/organizations"
            className="inline-flex h-8 items-center rounded-md border px-3 text-sm"
          >
            Back to organizations
          </Link>
        </div>
      </div>
    );
  }

  const org = query.data;
  const archived = org.archived_at !== null;
  const merged = org.merged_into_id !== null;

  return (
    <div className="space-y-6">
      <div>
        <Link href="/organizations" className="text-sm text-muted-foreground hover:underline">
          Organizations
        </Link>
        <div className="mt-1 flex flex-wrap items-center gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">{org.name}</h1>
          {merged && <span className="rounded-full bg-muted px-2 py-0.5 text-xs">Merged</span>}
          {archived && <span className="rounded-full bg-muted px-2 py-0.5 text-xs">Archived</span>}
        </div>
        {org.normalized_domain && (
          <p className="text-sm text-muted-foreground">{org.normalized_domain}</p>
        )}
        {!merged && (
          <Link href={`/organizations/${id}/visit-brief`} className="text-sm underline">
            Visit brief
          </Link>
        )}
      </div>

      <div
        role="tablist"
        aria-label="Organization sections"
        className="flex gap-1 overflow-x-auto border-b"
      >
        {tabs.map((t) => (
          <button
            key={t.id}
            role="tab"
            type="button"
            aria-selected={tab === t.id}
            onClick={() => selectTab(t.id)}
            className={cn(
              "whitespace-nowrap border-b-2 px-3 py-2 text-sm",
              tab === t.id
                ? "border-primary font-medium"
                : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div role="tabpanel">
        {tab === "overview" && merged && <MergedBanner key={org.updated_at} org={org} />}
        {tab === "overview" && !merged && (
          <div className="space-y-8">
            {archived && (
              <p className="rounded-md border p-3 text-sm text-muted-foreground">
                This organization is archived and hidden from the list. Unarchive it to bring it
                back.
              </p>
            )}
            <OrganizationForm key={org.updated_at} organization={org} />
            <DuplicatesPanel org={org} />
            <MergeHistory org={org} />
            {!archived && !productLoading && <PipelinePanel orgId={id} product={product} />}
            <div className="border-t pt-6">
              <h2 className="text-sm font-medium">{archived ? "Unarchive" : "Archive"}</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                {archived
                  ? "Show this organization in the list again."
                  : "Hide this organization from the list. Nothing is deleted."}
              </p>
              {actionError && (
                <p role="alert" className="mt-2 text-sm text-red-600">
                  {actionError}
                </p>
              )}
              <Button
                variant="outline"
                size="sm"
                className="mt-3"
                disabled={busy}
                onClick={() => void toggleArchive(archived)}
              >
                {archived ? "Unarchive organization" : "Archive organization"}
              </Button>
            </div>
          </div>
        )}
        {tab === "contacts" && <ContactsTab orgId={id} archived={archived || merged} />}
        {tab === "research" && <ResearchTab orgId={id} readOnly={merged} />}
        {tab === "solutions" && <BuilderPanel orgId={id} readOnly={merged} />}
        {tab === "communications" && <ConversationsTab orgId={id} />}
        {tab === "lead" && <LeadTab orgId={id} readOnly={merged} />}
      </div>
    </div>
  );
}
