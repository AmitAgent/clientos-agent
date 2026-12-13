"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";

import { Button } from "@/components/ui/button";
import { convertLead } from "@/features/clients/clients-client";

const CONVERTIBLE = ["interested", "human_intervention", "demo_scheduled"];

/** 18A: turn an interested lead into a client. Its whole history stays where it is. */
export function ConvertButton({ leadId, stage }: { leadId: string; stage: string }) {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  if (stage === "converted") {
    return (
      <Link href="/clients" className="text-sm underline">
        Converted: see Clients
      </Link>
    );
  }
  if (!CONVERTIBLE.includes(stage)) return null;
  return (
    <div className="space-y-1">
      <Button
        size="sm"
        onClick={async () => {
          const note = window.prompt("Convert to a client? Optional note (what was agreed):");
          if (note === null) return;
          setError(null);
          try {
            const client = await convertLead(leadId, { note: note.trim() || undefined });
            router.push(`/clients/${client.id}`);
          } catch (e) {
            setError(e instanceof Error ? e.message : "The lead could not be converted.");
          }
        }}
      >
        Convert to client
      </Button>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
    </div>
  );
}
