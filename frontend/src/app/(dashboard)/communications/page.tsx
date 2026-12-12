import { Suspense } from "react";

import { InboxPage } from "@/features/communications/InboxPage";

export const metadata = { title: "Communications · ClientOS AI" };

export default function Page() {
  return (
    <Suspense fallback={<p className="text-sm text-muted-foreground">Loading...</p>}>
      <InboxPage />
    </Suspense>
  );
}
