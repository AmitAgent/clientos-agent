"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { LogOut } from "lucide-react";

import { Button } from "@/components/ui/button";
import type { UserRead } from "@/lib/api";

export function UserMenu({ user }: { user: UserRead }) {
  const router = useRouter();
  const [pending, setPending] = useState(false);

  async function logout() {
    setPending(true);
    try {
      await fetch("/api/auth/logout", { method: "POST" });
    } finally {
      router.replace("/login");
      router.refresh();
    }
  }

  return (
    <div className="flex items-center gap-2 text-sm">
      <span
        className="hidden max-w-[14rem] truncate text-muted-foreground sm:inline"
        title={user.email}
      >
        {user.email}
      </span>
      <Button variant="ghost" size="icon" onClick={logout} disabled={pending} aria-label="Sign out">
        <LogOut />
      </Button>
    </div>
  );
}
