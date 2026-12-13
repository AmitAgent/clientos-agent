import { AuditLog } from "@/features/access/AuditLog";
import { MembersSettings } from "@/features/access/MembersSettings";
import { NotificationSettings } from "@/features/intervention/NotificationSettings";
import { IntegrationSettings } from "@/features/settings/IntegrationSettings";
import { MonitoringPanel } from "@/features/settings/MonitoringPanel";
import { PolicySettings } from "@/features/settings/PolicySettings";

export const metadata = { title: "Settings · ClientOS AI" };

export default function Page() {
  return (
    <div className="space-y-8">
      <h1 className="mx-auto max-w-3xl text-2xl font-semibold tracking-tight">Settings</h1>
      <IntegrationSettings />
      <PolicySettings />
      <NotificationSettings />
      <MembersSettings />
      <MonitoringPanel />
      <AuditLog />
    </div>
  );
}
