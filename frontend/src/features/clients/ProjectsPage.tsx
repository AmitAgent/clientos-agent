"use client";

import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge, Empty, ErrorNote, Loading, type Tone } from "@/features/builder/ui";
import {
  addRequirement,
  getProject,
  listProjects,
  updateMilestone,
  updateProject,
  updateRequirement,
  type Requirement,
} from "@/features/clients/clients-client";
import { useCan } from "@/lib/permissions";

const STATUS_TONE: Record<string, Tone> = {
  planned: "muted",
  active: "blue",
  on_hold: "muted",
  delivered: "green",
  cancelled: "red",
  todo: "muted",
  in_progress: "blue",
  done: "green",
  dropped: "red",
  slipped: "red",
};

/** 18D: every project. */
export function ProjectsPage() {
  const projects = useQuery({ queryKey: ["projects"], queryFn: () => listProjects() });
  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-semibold">Projects and delivery</h1>
      {projects.isPending && <Loading label="Loading projects" />}
      {projects.isError && <ErrorNote error={projects.error} />}
      {projects.data?.length === 0 && (
        <Empty>No projects yet. Start one from a client&apos;s Projects tab.</Empty>
      )}
      <ul className="divide-y rounded-lg border">
        {projects.data?.map((p) => (
          <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 p-3 text-sm">
            <Link href={`/projects/${p.id}`} className="font-medium hover:underline">
              {p.name}
            </Link>
            <span className="flex items-center gap-2 text-xs text-muted-foreground">
              <Badge tone={STATUS_TONE[p.status] ?? "muted"}>{p.status.replace("_", " ")}</Badge>
              {p.estimate_days !== null && `estimate ${p.estimate_days} d`}
              {p.actual_days !== null && ` · actual ${p.actual_days} d`}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function RequirementRow({
  projectId,
  requirement,
  canEdit,
  onChange,
}: {
  projectId: string;
  requirement: Requirement;
  canEdit: boolean;
  onChange: () => unknown;
}) {
  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) =>
      updateRequirement(projectId, requirement.id, body),
    onSuccess: onChange,
  });
  return (
    <li className="flex flex-wrap items-center justify-between gap-2 rounded-md border p-2 text-sm">
      <div>
        <p className="font-medium">{requirement.title}</p>
        {requirement.detail && (
          <p className="text-xs text-muted-foreground">{requirement.detail}</p>
        )}
      </div>
      <div className="flex items-center gap-2 text-xs">
        {requirement.estimate_days !== null && <span>est. {requirement.estimate_days} d</span>}
        {canEdit ? (
          <>
            <select
              aria-label={`Status of ${requirement.title}`}
              className="h-8 rounded-md border bg-transparent px-2"
              value={requirement.status}
              onChange={(e) => save.mutate({ status: e.target.value })}
            >
              {["todo", "in_progress", "delivered", "dropped"].map((s) => (
                <option key={s} value={s}>
                  {s.replace("_", " ")}
                </option>
              ))}
            </select>
            <Input
              aria-label={`Actual days for ${requirement.title}`}
              className="h-8 w-20"
              inputMode="decimal"
              placeholder="actual d"
              defaultValue={requirement.actual_days ?? ""}
              onBlur={(e) => {
                const value = Number(e.target.value);
                if (e.target.value && !Number.isNaN(value) && value !== requirement.actual_days)
                  save.mutate({ actual_days: value });
              }}
            />
          </>
        ) : (
          <Badge tone={STATUS_TONE[requirement.status] ?? "muted"}>{requirement.status}</Badge>
        )}
      </div>
      {save.isError && <ErrorNote error={save.error} />}
    </li>
  );
}

/** 18D: one project: requirements, milestones and the delivered features list. */
export function ProjectDetailPage({ projectId }: { projectId: string }) {
  const queryClient = useQueryClient();
  const canEdit = useCan("records.edit");
  const project = useQuery({
    queryKey: ["project", projectId],
    queryFn: () => getProject(projectId),
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["project", projectId] });
  const [title, setTitle] = useState("");
  const add = useMutation({
    mutationFn: () => addRequirement(projectId, title.trim()),
    onSuccess: async () => {
      setTitle("");
      await refresh();
    },
  });
  const status = useMutation({
    mutationFn: (value: string) => updateProject(projectId, { status: value }),
    onSuccess: refresh,
  });
  const milestone = useMutation({
    mutationFn: (args: { id: string; status: string }) =>
      updateMilestone(projectId, args.id, { status: args.status }),
    onSuccess: refresh,
  });
  if (project.isPending) return <Loading label="Loading project" />;
  if (project.isError) return <ErrorNote error={project.error} />;
  const p = project.data;
  return (
    <div className="space-y-6">
      <div className="space-y-1">
        <Link href={`/clients/${p.client_id}`} className="text-sm text-muted-foreground underline">
          Client
        </Link>
        <div className="flex flex-wrap items-center gap-2">
          <h1 className="text-2xl font-semibold">{p.name}</h1>
          {canEdit ? (
            <select
              aria-label="Project status"
              className="h-8 rounded-md border bg-transparent px-2 text-sm"
              value={p.status}
              onChange={(e) => status.mutate(e.target.value)}
            >
              {["planned", "active", "on_hold", "delivered", "cancelled"].map((s) => (
                <option key={s} value={s}>
                  {s.replace("_", " ")}
                </option>
              ))}
            </select>
          ) : (
            <Badge tone={STATUS_TONE[p.status] ?? "muted"}>{p.status}</Badge>
          )}
        </div>
        {p.summary && <p className="text-sm text-muted-foreground">{p.summary}</p>}
        <p className="text-sm">
          Estimate {p.estimate_days ?? "?"} days · actual so far {p.actual_days ?? 0} days
        </p>
      </div>

      <section className="space-y-2">
        <h2 className="text-lg font-medium">Requirements</h2>
        {p.requirements.length === 0 && <Empty>No requirements yet.</Empty>}
        <ul className="space-y-2">
          {p.requirements.map((r) => (
            <RequirementRow
              key={r.id}
              projectId={p.id}
              requirement={r}
              canEdit={canEdit}
              onChange={refresh}
            />
          ))}
        </ul>
        {canEdit && (
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              if (title.trim()) add.mutate();
            }}
          >
            <Input
              aria-label="New requirement"
              placeholder="Add a requirement"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
            />
            <Button size="sm" type="submit">
              Add
            </Button>
          </form>
        )}
      </section>

      <section className="space-y-2">
        <h2 className="text-lg font-medium">Milestones</h2>
        <ul className="space-y-2">
          {p.milestones.map((m) => (
            <li key={m.id} className="flex flex-wrap items-center justify-between gap-2 text-sm">
              <span>
                <span className="font-medium">{m.title}</span>{" "}
                <span className="text-muted-foreground">{m.goal}</span>
              </span>
              {canEdit ? (
                <select
                  aria-label={`Status of ${m.title}`}
                  className="h-8 rounded-md border bg-transparent px-2"
                  value={m.status}
                  onChange={(e) => milestone.mutate({ id: m.id, status: e.target.value })}
                >
                  {["planned", "in_progress", "done", "slipped"].map((s) => (
                    <option key={s} value={s}>
                      {s.replace("_", " ")}
                    </option>
                  ))}
                </select>
              ) : (
                <Badge tone={STATUS_TONE[m.status] ?? "muted"}>{m.status}</Badge>
              )}
            </li>
          ))}
        </ul>
      </section>

      <section className="space-y-2">
        <h2 className="text-lg font-medium">Delivered features</h2>
        {p.delivered.length === 0 && <Empty>Nothing delivered yet.</Empty>}
        <ul className="list-disc pl-5 text-sm">
          {p.delivered.map((r) => (
            <li key={r.id}>
              {r.title}
              {r.delivered_at && (
                <span className="text-xs text-muted-foreground">
                  {" "}
                  ({new Date(r.delivered_at).toLocaleDateString()})
                </span>
              )}
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
