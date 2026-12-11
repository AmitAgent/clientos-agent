"use client";

import { useMutation, useQuery } from "@tanstack/react-query";

import { Button } from "@/components/ui/button";
import { ErrorNote, Loading } from "@/features/builder/ui";
import { LeadDetail, useLeadRefresh } from "@/features/leads/LeadDetail";
import { createLead, getOrganizationLead } from "@/features/leads/lead-client";
import { ApiRequestError } from "@/features/organizations/client";

/** The organization profile's Lead tab (7C): its active lead, or a button to start one. */
export function LeadTab({ orgId, readOnly }: { orgId: string; readOnly: boolean }) {
  const refresh = useLeadRefresh();
  const lead = useQuery({
    queryKey: ["org-lead", orgId],
    queryFn: () => getOrganizationLead(orgId),
    retry: (count, error) =>
      !(error instanceof ApiRequestError && error.status === 404) && count < 1,
  });
  const start = useMutation({ mutationFn: () => createLead(orgId), onSuccess: refresh });

  if (lead.isPending) return <Loading label="Loading lead" />;
  if (lead.isError) {
    const missing = lead.error instanceof ApiRequestError && lead.error.status === 404;
    if (!missing) return <ErrorNote error={lead.error} />;
    return (
      <div className="space-y-3 rounded-lg border border-dashed p-8 text-center text-sm">
        <p className="text-muted-foreground">
          {readOnly
            ? "This organization was merged; its lead moved with it."
            : "This organization has no active lead."}
        </p>
        {!readOnly && (
          <Button size="sm" disabled={start.isPending} onClick={() => start.mutate()}>
            Start a lead
          </Button>
        )}
        {start.isError && <ErrorNote error={start.error} />}
      </div>
    );
  }
  return (
    <div className="max-w-2xl">
      <LeadDetail lead={lead.data} readOnly={readOnly} />
    </div>
  );
}
