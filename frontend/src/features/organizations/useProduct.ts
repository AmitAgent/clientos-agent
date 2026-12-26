import { useQuery } from "@tanstack/react-query";

import { getBuilder } from "@/features/builder/builder-client";

/** The existing product (Institute OS) an organization is a prospect for, or null. Its screens
 * then leave out the custom software steps. */
export function useProduct(orgId: string): { product: string | null; loading: boolean } {
  const query = useQuery({
    queryKey: ["builder", orgId],
    queryFn: () => getBuilder(orgId),
    refetchOnMount: "always", // it changes when the organization joins or leaves a campaign
  });
  return { product: query.data?.product ?? null, loading: query.isPending };
}
