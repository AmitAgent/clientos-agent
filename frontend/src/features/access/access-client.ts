/** Browser-side client for workspace members and roles (15A). */

import { request } from "@/features/organizations/client";
import type { Role } from "@/lib/permissions";

export interface Member {
  id: string;
  user_id: string;
  email: string;
  full_name: string | null;
  role: Role;
  created_at: string;
}

export const ROLES: { value: Role; label: string; description: string }[] = [
  { value: "owner", label: "Owner", description: "Everything, including the audit log." },
  {
    value: "admin",
    label: "Admin",
    description: "Everything except the audit log: settings, members, knowledge, privacy.",
  },
  {
    value: "sales",
    label: "Sales",
    description: "Records, campaigns, approving and sending, interventions and pipeline runs.",
  },
  { value: "viewer", label: "Viewer", description: "Read only." },
];

export const listMembers = () => request<Member[]>("/api/workspaces/current/members");
export const addMember = (email: string, role: Role) =>
  request<Member>("/api/workspaces/current/members", { method: "POST", body: { email, role } });
export const changeRole = (id: string, role: Role) =>
  request<Member>(`/api/workspaces/current/members/${id}`, { method: "PATCH", body: { role } });
export const removeMember = (id: string) =>
  request<void>(`/api/workspaces/current/members/${id}`, { method: "DELETE" });
