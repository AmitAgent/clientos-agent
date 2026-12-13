"use client";

import { useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { Input } from "@/components/ui/input";
import { Badge, Empty, ErrorNote, Loading } from "@/features/builder/ui";
import { ConversationView, LabelBadge } from "@/features/communications/ConversationView";
import {
  labelText,
  listConversations,
  type ConversationFilters,
  type ConversationSummary,
} from "@/features/communications/conversation-client";
import { pollWhenOffline, useLive } from "@/lib/realtime";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 50;
type Show = "all" | "attention" | "drafts" | "paused";

/** Communications (11G): one inbox for every channel. Filters by channel and by what needs the
 * owner (attention, drafts waiting, paused); the selected conversation opens beside the list. */
export function InboxPage() {
  const router = useRouter();
  const params = useSearchParams();
  const selected = params.get("c");
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const [channel, setChannel] = useState("");
  const [show, setShow] = useState<Show>("all");
  const [page, setPage] = useState(0);

  useEffect(() => {
    const timer = setTimeout(() => setQ(search), 300);
    return () => clearTimeout(timer);
  }, [search]);
  useEffect(() => setPage(0), [q, channel, show]);

  const filters: ConversationFilters = {
    q,
    channel,
    attention: show === "attention" || undefined,
    has_drafts: show === "drafts" || undefined,
    paused: show === "paused" || undefined,
    limit: PAGE_SIZE,
    offset: page * PAGE_SIZE,
  };
  const live = useLive();
  const list = useQuery({
    queryKey: ["conversations", filters],
    queryFn: () => listConversations(filters),
    refetchInterval: pollWhenOffline(live, 20000),
  });

  const open = (id: string | null) => {
    const next = new URLSearchParams(params.toString());
    if (id) next.set("c", id);
    else next.delete("c");
    router.replace(`/communications${next.toString() ? `?${next}` : ""}`, { scroll: false });
  };

  return (
    <div className="space-y-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight">Communications</h1>
        <p className="text-sm text-muted-foreground">
          Every conversation on every channel. Replies are drafted for your approval; nothing is
          sent automatically.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Input
          aria-label="Search conversations"
          placeholder="Search organization or contact"
          className="w-64"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />
        <select
          aria-label="Channel"
          className="h-9 rounded-md border bg-background px-2 text-sm"
          value={channel}
          onChange={(e) => setChannel(e.target.value)}
        >
          <option value="">All channels</option>
          <option value="email">Email</option>
          <option value="whatsapp">WhatsApp</option>
          <option value="voice">Calls</option>
          <option value="sms">SMS</option>
          <option value="linkedin">LinkedIn</option>
          <option value="form">Website forms</option>
          <option value="messenger">Messenger</option>
          <option value="instagram">Instagram</option>
        </select>
        <Link href="/communications/calls" className="text-sm underline">
          Calls
        </Link>
        <Link href="/communications/channels" className="text-sm underline">
          Channels
        </Link>
        <div role="group" aria-label="Show" className="flex gap-1">
          {(
            [
              ["all", "All"],
              ["attention", "Needs attention"],
              ["drafts", "Drafts waiting"],
              ["paused", "AI paused"],
            ] as const
          ).map(([value, text]) => (
            <button
              key={value}
              type="button"
              aria-pressed={show === value}
              onClick={() => setShow(value)}
              className={cn(
                "rounded-full border px-3 py-1 text-xs",
                show === value ? "border-primary bg-primary text-primary-foreground" : "",
              )}
            >
              {text}
            </button>
          ))}
        </div>
      </div>

      <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
        <div className="space-y-2">
          {list.isPending ? (
            <Loading label="Loading conversations" />
          ) : list.isError ? (
            <ErrorNote error={list.error} />
          ) : list.data.items.length === 0 ? (
            <Empty>No conversations match.</Empty>
          ) : (
            <>
              <ul className="divide-y rounded-md border" aria-label="Conversations">
                {list.data.items.map((item) => (
                  <ConversationRow
                    key={item.id}
                    item={item}
                    active={item.id === selected}
                    onOpen={() => open(item.id)}
                  />
                ))}
              </ul>
              {list.data.total > PAGE_SIZE && (
                <div className="flex items-center justify-between text-sm">
                  <button type="button" disabled={page === 0} onClick={() => setPage((p) => p - 1)}>
                    Previous
                  </button>
                  <span className="text-muted-foreground">
                    {page * PAGE_SIZE + 1}-{Math.min((page + 1) * PAGE_SIZE, list.data.total)} of{" "}
                    {list.data.total}
                  </span>
                  <button
                    type="button"
                    disabled={(page + 1) * PAGE_SIZE >= list.data.total}
                    onClick={() => setPage((p) => p + 1)}
                  >
                    Next
                  </button>
                </div>
              )}
            </>
          )}
        </div>
        <div className="min-w-0 rounded-md border p-4">
          {selected ? (
            <ConversationView key={selected} id={selected} />
          ) : (
            <Empty>Select a conversation.</Empty>
          )}
        </div>
      </div>
    </div>
  );
}

export function ConversationRow({
  item,
  active,
  onOpen,
}: {
  item: ConversationSummary;
  active: boolean;
  onOpen: () => void;
}) {
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        aria-current={active || undefined}
        className={cn("w-full p-3 text-left text-sm hover:bg-muted/50", active && "bg-muted")}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="truncate font-medium">{item.organization_name}</span>
          {item.last_message_at && (
            <time className="shrink-0 text-xs text-muted-foreground">
              {new Date(item.last_message_at).toLocaleDateString()}
            </time>
          )}
        </div>
        <p className="truncate text-xs text-muted-foreground">
          {item.contact_name ?? "No contact"} · {item.channels.map(labelText).join(", ")}
        </p>
        {item.last_message && (
          <p className="mt-1 line-clamp-2 text-xs">
            {item.last_message.direction === "outbound" ? "You: " : ""}
            {item.last_message.preview}
          </p>
        )}
        <div className="mt-1 flex flex-wrap gap-1">
          {item.needs_attention && <Badge tone="red">Needs attention</Badge>}
          {item.ai_paused && <Badge tone="amber">AI paused</Badge>}
          {item.pending_drafts > 0 && (
            <Badge tone="violet">
              {item.pending_drafts} draft{item.pending_drafts > 1 ? "s" : ""}
            </Badge>
          )}
          {item.last_label && <LabelBadge label={item.last_label} />}
        </div>
      </button>
    </li>
  );
}
