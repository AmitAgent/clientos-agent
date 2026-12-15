import { Suspense } from "react";

import { ExecutionsPage } from "@/features/agents/ExecutionsPage";

export const metadata = { title: "Agent runs · ClientOS AI" };

export default function Page() {
  return (
    <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
      <ExecutionsPage />
    </Suspense>
  );
}
