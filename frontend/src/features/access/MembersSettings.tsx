"use client";

/** Settings → Access (15A): who is in the workspace and what role each has. Owners and admins
 * can add existing users, change roles and remove members; only an owner can grant or change the
 * owner role, and the last owner stays. */

import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  ROLES,
  addMember,
  changeRole,
  listMembers,
  removeMember,
} from "@/features/access/access-client";
import { ErrorNote, Loading } from "@/features/builder/ui";
import { useAccess, useCan, type Role } from "@/lib/permissions";

const selectClass = "h-9 rounded-md border border-input bg-background px-2 text-sm";

export function MembersSettings() {
  const queryClient = useQueryClient();
  const access = useAccess();
  const canManage = useCan("members.manage");
  const members = useQuery({ queryKey: ["members"], queryFn: listMembers });
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("viewer");
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["members"] });
  const add = useMutation({
    mutationFn: () => addMember(email.trim(), role),
    onSuccess: async () => {
      setEmail("");
      await refresh();
    },
  });
  const update = useMutation({
    mutationFn: ({ id, next }: { id: string; next: Role }) => changeRole(id, next),
    onSettled: refresh,
  });
  const remove = useMutation({ mutationFn: removeMember, onSettled: refresh });
  // Only an owner may hand out or take away the owner role.
  const assignable = ROLES.filter((r) => r.value !== "owner" || access.role === "owner");

  return (
    <section className="mx-auto max-w-3xl space-y-4 rounded-lg border p-5">
      <div>
        <h2 className="text-lg font-semibold">Access</h2>
        <p className="text-sm text-muted-foreground">
          Your role: <span className="font-medium text-foreground">{access.role}</span>. Each role
          decides what a member can do; the server checks every request.
        </p>
      </div>
      <dl className="grid gap-1 text-sm sm:grid-cols-[6rem_1fr]">
        {ROLES.map((r) => (
          <div key={r.value} className="contents">
            <dt className="font-medium">{r.label}</dt>
            <dd className="text-muted-foreground">{r.description}</dd>
          </div>
        ))}
      </dl>
      {members.isPending ? (
        <Loading label="Loading members" />
      ) : members.isError ? (
        <ErrorNote error={members.error} />
      ) : (
        <ul className="divide-y rounded-md border">
          {members.data.map((m) => {
            const locked = m.role === "owner" && access.role !== "owner";
            return (
              <li key={m.id} className="flex flex-wrap items-center gap-3 px-3 py-2 text-sm">
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium">{m.full_name ?? m.email}</div>
                  <div className="truncate text-xs text-muted-foreground">{m.email}</div>
                </div>
                {canManage && !locked ? (
                  <>
                    <select
                      aria-label={`Role of ${m.email}`}
                      className={selectClass}
                      value={m.role}
                      disabled={update.isPending}
                      onChange={(e) => update.mutate({ id: m.id, next: e.target.value as Role })}
                    >
                      {assignable.map((r) => (
                        <option key={r.value} value={r.value}>
                          {r.label}
                        </option>
                      ))}
                    </select>
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={remove.isPending}
                      onClick={() => remove.mutate(m.id)}
                    >
                      Remove
                    </Button>
                  </>
                ) : (
                  <span className="rounded-full bg-muted px-2 py-0.5 text-xs">{m.role}</span>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {update.isError ? <ErrorNote error={update.error} /> : null}
      {remove.isError ? <ErrorNote error={remove.error} /> : null}
      {canManage ? (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            add.mutate();
          }}
        >
          <label className="flex-1 space-y-1 text-sm" htmlFor="member-email">
            <span className="block">Add an existing user by email</span>
            <Input
              id="member-email"
              type="email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              placeholder="name@example.com"
            />
          </label>
          <select
            aria-label="Role for the new member"
            className={selectClass}
            value={role}
            onChange={(e) => setRole(e.target.value as Role)}
          >
            {assignable.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </select>
          <Button type="submit" disabled={add.isPending || !email.includes("@")}>
            Add member
          </Button>
          {add.isError ? <ErrorNote error={add.error} /> : null}
        </form>
      ) : null}
    </section>
  );
}
