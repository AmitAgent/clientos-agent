import { redirect } from "next/navigation";

import { AppShell } from "@/components/layout/AppShell";
import { Providers } from "@/components/providers";
import type { Access } from "@/lib/permissions";
import { getSessionUser, getSessionWorkspace } from "@/lib/session";

export default async function DashboardLayout({ children }: { children: React.ReactNode }) {
  const user = await getSessionUser();
  if (!user) redirect("/api/auth/session-expired");
  const workspace = await getSessionWorkspace();
  const access: Access = workspace
    ? { role: workspace.role, permissions: workspace.permissions as Access["permissions"] }
    : { role: "viewer", permissions: ["view"] };
  return (
    <Providers access={access}>
      <AppShell user={user}>{children}</AppShell>
    </Providers>
  );
}
