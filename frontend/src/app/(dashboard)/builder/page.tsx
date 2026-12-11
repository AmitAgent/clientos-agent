import { Suspense } from "react";

import { BuilderPage } from "@/features/builder/BuilderPage";

export const metadata = { title: "AI Software Builder · ClientOS AI" };

export default function Page() {
  return (
    <div className="mx-auto max-w-6xl">
      <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
        <BuilderPage />
      </Suspense>
    </div>
  );
}
