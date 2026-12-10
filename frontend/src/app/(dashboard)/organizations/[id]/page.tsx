import { Suspense } from "react";

import { OrganizationProfile } from "@/features/organizations/OrganizationProfile";

export const metadata = { title: "Organization · ClientOS AI" };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <div className="mx-auto max-w-4xl">
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
        <OrganizationProfile id={id} />
      </Suspense>
    </div>
  );
}
