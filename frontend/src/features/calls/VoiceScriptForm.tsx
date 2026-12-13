"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { messageOf } from "@/features/builder/ui";
import type { CallScript } from "@/features/calls/calls-client";
import { request } from "@/features/organizations/client";

/** Voice settings of a campaign (16F): the call's purpose, up to two questions and the language.
 * The disclosure, permission question, value line and closing come from the script itself. */
export function VoiceScriptForm({
  campaignId,
  script,
  editable,
}: {
  campaignId: string;
  script: CallScript;
  editable: boolean;
}) {
  const client = useQueryClient();
  const [purpose, setPurpose] = useState(script.purpose ?? "");
  const [q1, setQ1] = useState(script.questions?.[0] ?? "");
  const [q2, setQ2] = useState(script.questions?.[1] ?? "");
  const [language, setLanguage] = useState<"en" | "hi">(script.language ?? "en");
  const [note, setNote] = useState<string | null>(null);

  const save = async () => {
    setNote(null);
    try {
      await request(`/api/campaigns/${campaignId}`, {
        method: "PATCH",
        body: {
          voice_script: {
            purpose: purpose.trim() || null,
            questions: [q1, q2].map((q) => q.trim()).filter(Boolean),
            language,
          },
        },
      });
      setNote("Saved.");
      void client.invalidateQueries({ queryKey: ["campaign", campaignId] });
    } catch (e) {
      setNote(messageOf(e));
    }
  };

  return (
    <section className="space-y-3 rounded-md border p-4" aria-label="Voice settings">
      <div>
        <h2 className="text-lg font-semibold">Voice settings</h2>
        <p className="text-sm text-muted-foreground">
          Every call opens by saying it is an automated assistant and that the call is recorded,
          then asks permission. Calls follow the voice rules (hours, DND, consent) whatever the
          campaign says.
        </p>
      </div>
      <fieldset disabled={!editable} className="space-y-2">
        <Input
          aria-label="Purpose"
          placeholder='Why you call, e.g. "about sending fee receipts on WhatsApp"'
          value={purpose}
          onChange={(e) => setPurpose(e.target.value)}
        />
        <Input
          aria-label="First question"
          placeholder="First question"
          value={q1}
          onChange={(e) => setQ1(e.target.value)}
        />
        <Input
          aria-label="Second question"
          placeholder="Second question (optional)"
          value={q2}
          onChange={(e) => setQ2(e.target.value)}
        />
        <select
          aria-label="Call language"
          className="h-9 rounded-md border bg-background px-2 text-sm"
          value={language}
          onChange={(e) => setLanguage(e.target.value as "en" | "hi")}
        >
          <option value="en">English</option>
          <option value="hi">Hindi</option>
        </select>
        <div>
          <Button size="sm" onClick={() => void save()}>
            Save voice settings
          </Button>
        </div>
      </fieldset>
      {note && (
        <p role="status" className="text-sm">
          {note}
        </p>
      )}
    </section>
  );
}
