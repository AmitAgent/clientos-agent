import { BackendStatusBadge } from "@/components/layout/BackendStatusBadge";
import { OverviewDashboard } from "@/features/overview/OverviewDashboard";

export const metadata = { title: "Overview · ClientOS AI" };

export default function Page() {
  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <div className="flex justify-end">
        <BackendStatusBadge />
      </div>
      <OverviewDashboard />
    </div>
  );
}
