import { Suspense } from "react";

import { LeadsPage } from "@/features/leads/LeadsPage";

export const metadata = { title: "Leads & CRM · ClientOS AI" };

export default function Page() {
  return (
    <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
      <LeadsPage />
    </Suspense>
  );
}
