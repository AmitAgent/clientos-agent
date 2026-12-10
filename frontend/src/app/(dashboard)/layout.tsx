import { redirect } from "next/navigation";

import { AppShell } from "@/components/layout/AppShell";
import { getSessionUser } from "@/lib/session";

export default async function DashboardLayout({ children }: { children: React.ReactNode }) {
  const user = await getSessionUser();
  if (!user) redirect("/api/auth/session-expired");
  return <AppShell user={user}>{children}</AppShell>;
}
