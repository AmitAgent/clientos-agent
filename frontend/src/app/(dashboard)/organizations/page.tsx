import { Suspense } from "react";

import { OrganizationsTable } from "@/features/organizations/OrganizationsTable";

export const metadata = { title: "Organizations · ClientOS AI" };

export default function Page() {
  return (
    <div className="mx-auto max-w-6xl">
      <h1 className="text-2xl font-semibold tracking-tight">Organizations</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Search and filter the organizations in your workspace.
      </p>
      <div className="mt-6">
        <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
          <OrganizationsTable />
        </Suspense>
      </div>
    </div>
  );
}
