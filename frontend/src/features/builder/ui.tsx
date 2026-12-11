"use client";

import type { ReactNode } from "react";

import type { Assumption, Range } from "@/features/builder/builder-client";
import { cn } from "@/lib/utils";

export const messageOf = (error: unknown) =>
  error instanceof Error ? error.message : "Something went wrong.";

export type Tone = "blue" | "violet" | "amber" | "green" | "red" | "muted";

const TONES: Record<Tone, string> = {
  blue: "bg-blue-100 text-blue-800 dark:bg-blue-950 dark:text-blue-200",
  violet: "bg-violet-100 text-violet-800 dark:bg-violet-950 dark:text-violet-200",
  amber: "bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200",
  green: "bg-green-100 text-green-800 dark:bg-green-950 dark:text-green-200",
  red: "bg-red-100 text-red-800 dark:bg-red-950 dark:text-red-200",
  muted: "bg-muted text-muted-foreground",
};

export function Badge({
  tone,
  title,
  children,
}: {
  tone: Tone;
  title?: string;
  children: ReactNode;
}) {
  return (
    <span
      title={title}
      className={cn("whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium", TONES[tone])}
    >
      {children}
    </span>
  );
}

/** How certain an item is: confirmed by a person, backed by a source, or a hypothesis. */
export function CertaintyBadge({ status, basis }: { status?: string; basis?: string }) {
  if (status === "confirmed") {
    return (
      <Badge tone="green" title="Confirmed by a person.">
        Confirmed
      </Badge>
    );
  }
  if (status === "rejected") {
    return (
      <Badge tone="red" title="Rejected: never used by later stages.">
        Rejected
      </Badge>
    );
  }
  if (basis === "sourced") {
    return (
      <Badge tone="blue" title="Backed by a sourced research claim, not yet confirmed.">
        Sourced · to confirm
      </Badge>
    );
  }
  return (
    <Badge tone="amber" title="A hypothesis from the industry pack or the model. Confirm it.">
      Hypothesis
    </Badge>
  );
}

export function AssumptionBadge({ label }: { label: string }) {
  if (label === "confirmed") return <Badge tone="green">confirmed</Badge>;
  if (label === "sourced") return <Badge tone="blue">sourced</Badge>;
  return <Badge tone="amber">assumption</Badge>;
}

const number = (value: number) =>
  value >= 100 ? Math.round(value).toLocaleString() : Number(value.toFixed(1)).toString();

export const range = (value: Range | null | undefined, unit = "") =>
  value ? `${number(value.low)}–${number(value.high)}${unit ? ` ${unit}` : ""}` : "–";

export function AssumptionTable({ items }: { items: Assumption[] }) {
  if (items.length === 0) return null;
  return (
    <table className="w-full text-left text-xs">
      <thead className="text-muted-foreground">
        <tr>
          <th className="py-1 pr-2 font-normal">Assumption</th>
          <th className="py-1 pr-2 font-normal">Range (likely)</th>
          <th className="py-1 font-normal">Basis</th>
        </tr>
      </thead>
      <tbody>
        {items.map((item, index) => (
          <tr key={`${item.name}-${index}`} className="border-t">
            <td className="py-1 pr-2">
              {item.applies_to ? `${item.applies_to}: ` : ""}
              {item.name}
            </td>
            <td className="py-1 pr-2">
              {range(item, item.unit)} ({number(item.base)})
            </td>
            <td className="py-1">
              <AssumptionBadge label={item.label} />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function Loading({ label }: { label: string }) {
  return (
    <div className="h-24 animate-pulse rounded-lg bg-muted" role="status" aria-label={label} />
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-lg border border-dashed p-8 text-center text-sm text-muted-foreground">
      {children}
    </div>
  );
}

export function ErrorNote({ error }: { error: unknown }) {
  return (
    <p role="alert" className="text-sm text-red-600">
      {messageOf(error)}
    </p>
  );
}

export interface StageProps {
  orgId: string;
  readOnly: boolean;
  onChanged: () => void;
}
