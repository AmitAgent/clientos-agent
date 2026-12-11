import { Suspense } from "react";

import { CampaignDetail } from "@/features/campaigns/CampaignDetail";

export const metadata = { title: "Campaign · ClientOS AI" };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
      <CampaignDetail id={id} />
    </Suspense>
  );
}
