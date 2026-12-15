"use client";

/**
 * Role-based access in the UI (15A). The dashboard layout loads the caller's role and
 * permissions from /workspaces/current; components hide what the role may not do. The backend
 * enforces the same matrix (backend/app/core/permissions.py), so hiding is a convenience only.
 */

import { createContext, useContext } from "react";

export type Permission =
  | "view"
  | "records.edit"
  | "outreach.edit"
  | "outreach.approve"
  | "suppression.add"
  | "suppression.remove"
  | "interventions.handle"
  | "pipeline.run"
  | "knowledge.manage"
  | "settings.manage"
  | "members.manage"
  | "privacy.manage"
  | "audit.view"
  | "billing.view"
  | "billing.manage";

export type Role = "owner" | "admin" | "sales" | "viewer";

export interface Access {
  role: Role;
  permissions: Permission[];
}

// Until the role is known, allow nothing beyond reading.
const AccessContext = createContext<Access>({ role: "viewer", permissions: ["view"] });

export function AccessProvider({
  access,
  children,
}: {
  access: Access;
  children: React.ReactNode;
}) {
  return <AccessContext.Provider value={access}>{children}</AccessContext.Provider>;
}

export function useAccess(): Access {
  return useContext(AccessContext);
}

export function useCan(permission: Permission): boolean {
  return useContext(AccessContext).permissions.includes(permission);
}

/** Renders its children only when the caller's role has the permission. */
export function Can({
  permission,
  children,
  fallback = null,
}: {
  permission: Permission;
  children: React.ReactNode;
  fallback?: React.ReactNode;
}) {
  return useCan(permission) ? <>{children}</> : <>{fallback}</>;
}
