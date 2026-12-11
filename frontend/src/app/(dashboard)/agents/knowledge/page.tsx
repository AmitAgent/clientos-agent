import Link from "next/link";

import { KnowledgeManager } from "@/features/knowledge/KnowledgeManager";

export const metadata = { title: "Knowledge · ClientOS AI" };

export default function Page() {
  return (
    <div className="mx-auto max-w-6xl">
      <p className="text-sm text-muted-foreground">
        <Link href="/agents" className="hover:underline">
          Agent Management
        </Link>{" "}
        / Knowledge
      </p>
      <h1 className="mt-1 text-2xl font-semibold tracking-tight">Knowledge</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Company knowledge the agents answer from. Only approved, indexed documents are searched.
      </p>
      <div className="mt-6">
        <KnowledgeManager />
      </div>
    </div>
  );
}
