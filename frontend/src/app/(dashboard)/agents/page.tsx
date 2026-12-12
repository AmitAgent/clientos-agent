import Link from "next/link";
import { Activity, BookOpen, Construction } from "lucide-react";

export const metadata = { title: "Agent Management · ClientOS AI" };

export default function Page() {
  return (
    <div className="mx-auto max-w-3xl">
      <h1 className="text-2xl font-semibold tracking-tight">Agent Management</h1>
      <p className="mt-1 text-sm text-muted-foreground">
        Knowledge, agent runs and agent controls.
      </p>
      <div className="mt-8 grid gap-4 sm:grid-cols-2">
        <Link
          href="/agents/knowledge"
          className="rounded-lg border p-5 transition-colors hover:bg-accent/60"
        >
          <BookOpen className="mb-3 size-6 text-muted-foreground" aria-hidden />
          <p className="font-medium">Knowledge</p>
          <p className="mt-1 text-sm text-muted-foreground">
            Upload, approve and test the company knowledge agents answer from.
          </p>
        </Link>
        <Link
          href="/agents/executions"
          className="rounded-lg border p-5 transition-colors hover:bg-accent/60"
        >
          <Activity className="mb-3 size-6 text-muted-foreground" aria-hidden />
          <p className="font-medium">Agent runs</p>
          <p className="mt-1 text-sm text-muted-foreground">
            Watch pipeline runs live, answer their reviews, and pause, cancel or retry them.
          </p>
        </Link>
        <div className="rounded-lg border border-dashed p-5 text-muted-foreground">
          <Construction className="mb-3 size-6" aria-hidden />
          <p className="font-medium text-foreground">Agent controls</p>
          <p className="mt-1 text-sm">Built in subphase 14C.</p>
        </div>
      </div>
    </div>
  );
}
