"use client";

import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

import { AccessProvider, type Access } from "@/lib/permissions";
import { RealtimeProvider } from "@/lib/realtime";

export function Providers({
  children,
  access = { role: "viewer", permissions: ["view"] },
}: {
  children: React.ReactNode;
  access?: Access;
}) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: { queries: { staleTime: 30_000, refetchOnWindowFocus: false } },
      }),
  );
  return (
    <QueryClientProvider client={client}>
      <AccessProvider access={access}>
        <RealtimeProvider>{children}</RealtimeProvider>
      </AccessProvider>
    </QueryClientProvider>
  );
}
