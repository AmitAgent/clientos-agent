import { PagePlaceholder } from "@/components/layout/PagePlaceholder";
import { NotificationSettings } from "@/features/intervention/NotificationSettings";

export const metadata = { title: "Settings · ClientOS AI" };

export default function Page() {
  return (
    <div className="space-y-8">
      <NotificationSettings />
      <PagePlaceholder
        title="Settings"
        description="Integrations and access."
        arrivesIn="14B, 15A"
      />
    </div>
  );
}
