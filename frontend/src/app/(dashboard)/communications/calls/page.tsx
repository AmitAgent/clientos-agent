import { Suspense } from "react";

import { CallsPage } from "@/features/calls/CallsPage";

export const metadata = { title: "Calls · ClientOS AI" };

export default function Page() {
  return (
    <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
      <CallsPage />
    </Suspense>
  );
}
