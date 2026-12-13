"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { PASTE_CHANNELS, pasteReply } from "@/features/channels/channels-client";

/** 17C: record what someone wrote on LinkedIn (or anywhere ClientOS cannot read). It joins the
 * contact's conversation and is classified like any reply. */
export function PasteReply({ contactId, onDone }: { contactId: string; onDone: () => void }) {
  const [channel, setChannel] = useState("linkedin");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await pasteReply({ contact_id: contactId, channel, body: body.trim() });
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The reply could not be recorded.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      className="w-full space-y-2 rounded-md border p-3"
      aria-label="Paste a reply"
      onSubmit={(e) => {
        e.preventDefault();
        if (body.trim()) void submit();
      }}
    >
      <label className="flex items-center gap-2 text-sm">
        Where they wrote
        <select
          className="h-8 rounded-md border bg-transparent px-2 text-sm"
          value={channel}
          onChange={(e) => setChannel(e.target.value)}
        >
          {PASTE_CHANNELS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
      </label>
      <textarea
        aria-label="Their message"
        className="min-h-20 w-full rounded-md border bg-transparent p-2 text-sm"
        value={body}
        onChange={(e) => setBody(e.target.value)}
      />
      <div className="flex gap-2">
        <Button size="sm" type="submit" disabled={busy}>
          Record reply
        </Button>
        <Button size="sm" type="button" variant="ghost" onClick={onDone}>
          Cancel
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
    </form>
  );
}
