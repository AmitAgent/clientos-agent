/** Browser-side client for the organizations list. It calls the Next route handler, not FastAPI. */

export const PAGE_SIZE = 25;

export type SortKey = "name_asc" | "name_desc" | "newest" | "oldest";

export const SORT_OPTIONS: { value: SortKey; label: string }[] = [
  { value: "name_asc", label: "Name (A to Z)" },
  { value: "name_desc", label: "Name (Z to A)" },
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
];

const SORT_PARAMS: Record<SortKey, { sort: string; order: string }> = {
  name_asc: { sort: "name", order: "asc" },
  name_desc: { sort: "name", order: "desc" },
  newest: { sort: "created_at", order: "desc" },
  oldest: { sort: "created_at", order: "asc" },
};

/** "" is no filter; a number is a minimum. Unknown strength never matches a minimum. */
export const STRENGTH_OPTIONS = [
  { value: "", label: "Any student strength" },
  { value: "known", label: "Strength recorded" },
  { value: "unknown", label: "Strength unknown" },
  { value: "200", label: "200+ students" },
  { value: "500", label: "500+ students" },
  { value: "1000", label: "1,000+ students" },
] as const;

export interface OrganizationFilters {
  q: string;
  state: string;
  industry: string;
  source: string;
  strength: string;
  sort: SortKey;
  page: number;
}

export interface Organization {
  id: string;
  name: string;
  industry: string | null;
  website: string | null;
  normalized_domain: string | null;
  country: string | null;
  state: string | null;
  city: string | null;
  phone_e164: string | null;
  student_strength: number | null;
  source: string;
  created_at: string;
}

export interface OrganizationPage {
  items: Organization[];
  total: number;
  limit: number;
  offset: number;
}

export class ListError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ListError";
  }
}

export async function listOrganizations(
  filters: OrganizationFilters,
  signal?: AbortSignal,
): Promise<OrganizationPage> {
  const params = new URLSearchParams();
  for (const key of ["q", "state", "industry", "source"] as const) {
    const value = filters[key].trim();
    if (value) params.set(key, value);
  }
  if (filters.strength === "known" || filters.strength === "unknown") {
    params.set("strength_known", String(filters.strength === "known"));
  } else if (filters.strength) {
    params.set("min_students", filters.strength);
  }
  const { sort, order } = SORT_PARAMS[filters.sort];
  params.set("sort", sort);
  params.set("order", order);
  params.set("limit", String(PAGE_SIZE));
  params.set("offset", String((filters.page - 1) * PAGE_SIZE));

  let response: Response;
  try {
    response = await fetch(`/api/organizations?${params.toString()}`, {
      signal,
      headers: { Accept: "application/json" },
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    throw new ListError(0, "Cannot reach the server.");
  }

  if (!response.ok) {
    let message = `Request failed with status ${response.status}.`;
    try {
      const data = (await response.json()) as { error?: { message?: string } };
      message = data.error?.message ?? message;
    } catch {
      // Non-JSON error body: keep the generic message.
    }
    throw new ListError(response.status, message);
  }
  return (await response.json()) as OrganizationPage;
}
