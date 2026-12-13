import { Suspense } from "react";
import Link from "next/link";

import { DiscoverButton } from "@/features/organizations/DiscoveryPanel";
import { ImportButton } from "@/features/organizations/ImportDialog";
import { OrganizationsTable } from "@/features/organizations/OrganizationsTable";
import { Can } from "@/lib/permissions";

export const metadata = { title: "Organizations · ClientOS AI" };

export default function Page() {
  return (
    <div className="mx-auto max-w-6xl">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Organizations</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Search and filter the organizations in your workspace.
          </p>
        </div>
        <Can permission="records.edit">
          <div className="flex shrink-0 gap-2">
            <DiscoverButton />
            <ImportButton />
            <Link
              href="/organizations/new"
              className="inline-flex h-9 items-center rounded-md bg-primary px-4 text-sm font-medium text-primary-foreground hover:bg-primary/90"
            >
              New organization
            </Link>
          </div>
        </Can>
      </div>
      <div className="mt-6">
        <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
          <OrganizationsTable />
        </Suspense>
      </div>
    </div>
  );
}
