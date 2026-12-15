import { Suspense } from "react";

import { InterventionPage } from "@/features/intervention/InterventionPage";

export const metadata = { title: "Human Intervention · ClientOS AI" };

export default function Page() {
  return (
    <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
      <InterventionPage />
    </Suspense>
  );
}
