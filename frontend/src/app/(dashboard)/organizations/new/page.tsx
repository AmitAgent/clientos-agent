import { OrganizationForm } from "@/features/organizations/OrganizationForm";

export const metadata = { title: "New organization · ClientOS AI" };

export default function Page() {
  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="text-2xl font-semibold tracking-tight">New organization</h1>
      <p className="mt-1 text-sm text-muted-foreground">Add an organization to your workspace.</p>
      <div className="mt-6">
        <OrganizationForm />
      </div>
    </div>
  );
}
