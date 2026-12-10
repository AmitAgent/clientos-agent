import { BackendStatusBadge } from "@/components/layout/BackendStatusBadge";
import { PagePlaceholder } from "@/components/layout/PagePlaceholder";

export const metadata = { title: "Overview · ClientOS AI" };

export default function Page() {
  return (
    <div className="space-y-6">
      <div className="mx-auto flex max-w-3xl justify-end">
        <BackendStatusBadge />
      </div>
      <PagePlaceholder title="Overview" description="MVP metrics at a glance." arrivesIn="14A" />
    </div>
  );
}
