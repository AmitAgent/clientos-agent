"use client";

import { useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { Empty, ErrorNote, Loading } from "@/features/builder/ui";
import { ConversationView } from "@/features/communications/ConversationView";
import { ConversationRow } from "@/features/communications/InboxPage";
import { listConversations } from "@/features/communications/conversation-client";

/** The organization's Communications tab (11G): its conversations on every channel. */
export function ConversationsTab({ orgId }: { orgId: string }) {
  const [selected, setSelected] = useState<string | null>(null);
  const list = useQuery({
    queryKey: ["conversations", { organization_id: orgId }],
    queryFn: () => listConversations({ organization_id: orgId, limit: 50 }),
  });
  if (list.isPending) return <Loading label="Loading conversations" />;
  if (list.isError) return <ErrorNote error={list.error} />;
  if (list.data.items.length === 0) return <Empty>No messages with this organization yet.</Empty>;
  const current = selected ?? list.data.items[0].id;
  return (
    <div className="grid gap-4 md:grid-cols-[16rem_1fr]">
      <ul className="divide-y rounded-md border" aria-label="Conversations">
        {list.data.items.map((item) => (
          <ConversationRow
            key={item.id}
            item={item}
            active={item.id === current}
            onOpen={() => setSelected(item.id)}
          />
        ))}
      </ul>
      <div className="min-w-0">
        <ConversationView key={current} id={current} />
      </div>
    </div>
  );
}
