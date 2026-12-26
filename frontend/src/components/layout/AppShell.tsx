"use client";

import { useEffect, useState } from "react";
import { usePathname } from "next/navigation";
import { Menu, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Sidebar } from "@/components/layout/Sidebar";
import { UserMenu } from "@/components/layout/UserMenu";
import { NotificationBell } from "@/features/intervention/NotificationBell";
import type { UserRead } from "@/lib/api";
import { NAV_ITEMS } from "@/config/navigation";
import { cn } from "@/lib/utils";

export function AppShell({ children, user }: { children: React.ReactNode; user: UserRead }) {
  const [open, setOpen] = useState(false);
  const pathname = usePathname();

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  const current =
    NAV_ITEMS.find((i) => (i.href === "/" ? pathname === "/" : pathname.startsWith(i.href)))
      ?.title ?? "ClientOS AI";

  return (
    <div className="min-h-screen md:grid md:grid-cols-[16rem_1fr] print:block print:min-h-0">
      {/* Desktop and tablet-up sidebar */}
      <aside className="sticky top-0 hidden h-screen overflow-y-auto border-r border-sidebar-border bg-sidebar text-sidebar-foreground md:block print:hidden">
        <Sidebar />
      </aside>

      {/* Below tablet width: collapsed into a drawer */}
      <div
        className={cn("fixed inset-0 z-40 md:hidden", open ? "block" : "hidden")}
        role="dialog"
        aria-modal="true"
        aria-label="Navigation menu"
      >
        <button
          type="button"
          aria-label="Close menu"
          className="absolute inset-0 bg-black/40"
          onClick={() => setOpen(false)}
        />
        <aside className="relative h-full w-64 overflow-y-auto border-r border-sidebar-border bg-sidebar text-sidebar-foreground shadow-lg">
          <Button
            variant="ghost"
            size="icon"
            className="absolute right-2 top-2"
            onClick={() => setOpen(false)}
            aria-label="Close menu"
          >
            <X />
          </Button>
          <Sidebar onNavigate={() => setOpen(false)} />
        </aside>
      </div>

      <div className="flex min-w-0 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b bg-background/95 px-4 backdrop-blur md:hidden print:hidden">
          <Button
            variant="ghost"
            size="icon"
            onClick={() => setOpen(true)}
            aria-label="Open menu"
            aria-expanded={open}
          >
            <Menu />
          </Button>
          <span className="font-medium">{current}</span>
          <div className="ml-auto flex items-center gap-1">
            <NotificationBell />
            <UserMenu user={user} />
          </div>
        </header>
        <div className="hidden items-center justify-end gap-2 border-b px-8 py-3 md:flex print:hidden">
          <NotificationBell />
          <UserMenu user={user} />
        </div>
        {/* Printed: the page margin (globals.css) replaces the padding, which could otherwise spill
            onto an empty last page. */}
        <main className="flex-1 p-4 md:p-8 print:p-0">{children}</main>
      </div>
    </div>
  );
}
