"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Bell } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Badge, ErrorNote, Loading } from "@/features/builder/ui";
import {
  listNotifications,
  readAllNotifications,
  readNotification,
  type Notification,
} from "@/features/intervention/intervention-client";
import { pollWhenOffline, useLive } from "@/lib/realtime";
import { cn } from "@/lib/utils";

/** The notification bell (12F): unread count, the latest items, mark read. Realtime keeps it
 * current; it polls every 30 s while the socket is down. */
export function NotificationBell() {
  const live = useLive();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const list = useQuery({
    queryKey: ["notifications"],
    queryFn: () => listNotifications(),
    refetchInterval: pollWhenOffline(live, 30_000),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["notifications"] });
  const read = useMutation({ mutationFn: readNotification, onSuccess: refresh });
  const readAll = useMutation({ mutationFn: readAllNotifications, onSuccess: refresh });

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    const onClick = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
    };
  }, [open]);

  const unread = list.data?.unread ?? 0;
  return (
    <div className="relative" ref={box}>
      <Button
        variant="ghost"
        size="icon"
        aria-label={unread ? `Notifications, ${unread} unread` : "Notifications"}
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <Bell />
        {unread > 0 && (
          <span className="absolute -right-0.5 -top-0.5 min-w-4 rounded-full bg-red-600 px-1 text-center text-[10px] font-semibold leading-4 text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </Button>
      {open && (
        <div
          role="dialog"
          aria-label="Notifications"
          className="absolute right-0 z-50 mt-2 w-80 max-w-[calc(100vw-2rem)] rounded-md border bg-background shadow-lg"
        >
          <div className="flex items-center justify-between border-b px-3 py-2">
            <span className="text-sm font-medium">Notifications</span>
            <span className="flex items-center gap-2">
              <span
                className={cn("text-xs", live ? "text-green-700" : "text-muted-foreground")}
                title={live ? "Live updates" : "Live updates are off; checking every 30 seconds"}
              >
                {live ? "Live" : "Polling"}
              </span>
              <Button
                size="sm"
                variant="ghost"
                disabled={!unread || readAll.isPending}
                onClick={() => readAll.mutate()}
              >
                Mark all read
              </Button>
            </span>
          </div>
          <div className="max-h-96 overflow-y-auto">
            {list.isPending && (
              <div className="p-3">
                <Loading label="Loading notifications" />
              </div>
            )}
            {list.isError && (
              <div className="p-3">
                <ErrorNote error={list.error} />
              </div>
            )}
            {list.data && list.data.items.length === 0 && (
              <p className="p-3 text-sm text-muted-foreground">Nothing yet.</p>
            )}
            <ul>
              {list.data?.items.map((item) => (
                <NotificationItem
                  key={item.id}
                  item={item}
                  onOpen={() => {
                    if (!item.read_at) read.mutate(item.id);
                    setOpen(false);
                  }}
                />
              ))}
            </ul>
          </div>
          <div className="border-t px-3 py-2 text-right">
            <Link
              href="/intervention"
              className="text-xs hover:underline"
              onClick={() => setOpen(false)}
            >
              Open the intervention queue
            </Link>
          </div>
        </div>
      )}
    </div>
  );
}

function NotificationItem({ item, onOpen }: { item: Notification; onOpen: () => void }) {
  const body = (
    <>
      <span className="flex items-center gap-2">
        {!item.read_at && (
          <span className="size-2 shrink-0 rounded-full bg-blue-600" aria-label="Unread" />
        )}
        <span className="truncate text-sm font-medium">{item.title}</span>
        {item.urgency === "high" && <Badge tone="red">High</Badge>}
      </span>
      {item.body && <span className="line-clamp-2 text-xs text-muted-foreground">{item.body}</span>}
      <span className="text-xs text-muted-foreground">
        {new Date(item.deliver_after).toLocaleString()}
      </span>
    </>
  );
  const className = "flex flex-col gap-0.5 border-b px-3 py-2 text-left hover:bg-accent";
  return (
    <li>
      {item.link ? (
        <Link href={item.link} className={className} onClick={onOpen}>
          {body}
        </Link>
      ) : (
        <button type="button" className={cn(className, "w-full")} onClick={onOpen}>
          {body}
        </button>
      )}
    </li>
  );
}
