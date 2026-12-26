import { VisitBriefPage } from "@/features/organizations/VisitBrief";

export const metadata = { title: "Visit brief · ClientOS AI" };

export default async function Page({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return (
    <div className="mx-auto max-w-3xl">
      <VisitBriefPage id={id} />
    </div>
  );
}
