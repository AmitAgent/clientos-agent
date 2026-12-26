"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Search } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  ListError,
  PAGE_SIZE,
  SORT_OPTIONS,
  STRENGTH_OPTIONS,
  listOrganizations,
  type Organization,
  type OrganizationFilters,
  type SortKey,
} from "@/features/organizations/api";
import { cn } from "@/lib/utils";

type TextFilters = Pick<OrganizationFilters, "q" | "state" | "industry" | "source" | "strength">;

const TEXT_FIELDS = ["q", "state", "industry", "source", "strength"] as const;
const SORT_VALUES = new Set<string>(SORT_OPTIONS.map((o) => o.value));
const STRENGTH_VALUES = new Set<string>(STRENGTH_OPTIONS.map((o) => o.value));
const EMPTY_TEXT: TextFilters = { q: "", state: "", industry: "", source: "", strength: "" };

const textKey = (f: TextFilters) =>
  JSON.stringify([f.q, f.state, f.industry, f.source, f.strength]);

function parseFilters(params: URLSearchParams): OrganizationFilters {
  const sort = params.get("sort") ?? "";
  const page = Number.parseInt(params.get("page") ?? "1", 10);
  return {
    q: params.get("q") ?? "",
    state: params.get("state") ?? "",
    industry: params.get("industry") ?? "",
    source: params.get("source") ?? "",
    strength: STRENGTH_VALUES.has(params.get("strength") ?? "")
      ? (params.get("strength") ?? "")
      : "",
    sort: SORT_VALUES.has(sort) ? (sort as SortKey) : "name_asc",
    page: Number.isFinite(page) && page >= 1 ? page : 1,
  };
}

function toQuery(filters: OrganizationFilters): string {
  const params = new URLSearchParams();
  for (const key of TEXT_FIELDS) {
    if (filters[key]) params.set(key, filters[key]);
  }
  if (filters.sort !== "name_asc") params.set("sort", filters.sort);
  if (filters.page > 1) params.set("page", String(filters.page));
  return params.toString();
}

const controlClass =
  "h-9 w-full rounded-md border border-input bg-background px-3 text-sm shadow-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring";

function location(org: Organization): string {
  return [org.city, org.state].filter(Boolean).join(", ") || "-";
}

export function OrganizationsTable() {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { q, state, industry, source, strength, sort, page } = parseFilters(searchParams);

  const [draft, setDraft] = useState<TextFilters>({ q, state, industry, source, strength });
  const lastPushed = useRef(textKey({ q, state, industry, source, strength }));

  const navigate = useCallback(
    (next: OrganizationFilters, mode: "push" | "replace") => {
      const query = toQuery(next);
      const url = query ? `${pathname}?${query}` : pathname;
      if (mode === "push") window.history.pushState(null, "", url);
      else window.history.replaceState(null, "", url);
    },
    [pathname],
  );

  // URL to inputs: only for changes we did not push ourselves (for example the back button).
  useEffect(() => {
    const key = textKey({ q, state, industry, source, strength });
    if (key === lastPushed.current) return;
    lastPushed.current = key;
    setDraft({ q, state, industry, source, strength });
  }, [q, state, industry, source, strength]);

  // Inputs to URL, debounced.
  useEffect(() => {
    if (textKey(draft) === textKey({ q, state, industry, source, strength })) return;
    const id = window.setTimeout(() => {
      lastPushed.current = textKey(draft);
      navigate({ ...draft, sort, page: 1 }, "replace");
    }, 300);
    return () => window.clearTimeout(id);
  }, [draft, q, state, industry, source, strength, sort, navigate]);

  const query = useQuery({
    queryKey: ["organizations", q, state, industry, source, strength, sort, page],
    queryFn: ({ signal }) =>
      listOrganizations({ q, state, industry, source, strength, sort, page }, signal),
    placeholderData: keepPreviousData,
    retry: (count, error) =>
      !(error instanceof ListError && error.status >= 400 && error.status < 500) && count < 1,
  });
  const data = query.data;

  useEffect(() => {
    if (query.error instanceof ListError && query.error.status === 401) {
      window.location.assign("/api/auth/session-expired");
    }
  }, [query.error]);

  // A filter change can leave the current page past the end: jump to the last page.
  useEffect(() => {
    if (data && data.total > 0 && data.items.length === 0 && page > 1) {
      const lastPage = Math.max(1, Math.ceil(data.total / PAGE_SIZE));
      navigate({ q, state, industry, source, strength, sort, page: lastPage }, "replace");
    }
  }, [data, page, q, state, industry, source, strength, sort, navigate]);

  const hasFilters = Boolean(q || state || industry || source || strength);
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const from = total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
  const to = Math.min(page * PAGE_SIZE, total);

  function clearFilters() {
    lastPushed.current = textKey(EMPTY_TEXT);
    setDraft(EMPTY_TEXT);
    navigate({ ...EMPTY_TEXT, sort, page: 1 }, "replace");
  }

  function goToPage(next: number) {
    navigate({ q, state, industry, source, strength, sort, page: next }, "push");
  }

  return (
    <div className="space-y-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-[2fr_1fr_1fr_1fr_1fr_1fr]">
        <div className="relative">
          <Search
            className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground"
            aria-hidden
          />
          <Input
            type="search"
            aria-label="Search organizations"
            placeholder="Search name or website"
            className="pl-9"
            value={draft.q}
            onChange={(e) => setDraft((d) => ({ ...d, q: e.target.value }))}
          />
        </div>
        <Input
          aria-label="Filter by state"
          placeholder="State"
          value={draft.state}
          onChange={(e) => setDraft((d) => ({ ...d, state: e.target.value }))}
        />
        <Input
          aria-label="Filter by industry"
          placeholder="Industry"
          value={draft.industry}
          onChange={(e) => setDraft((d) => ({ ...d, industry: e.target.value }))}
        />
        <Input
          aria-label="Filter by source"
          placeholder="Source"
          value={draft.source}
          onChange={(e) => setDraft((d) => ({ ...d, source: e.target.value }))}
        />
        <select
          aria-label="Filter by student strength"
          className={controlClass}
          value={draft.strength}
          onChange={(e) => setDraft((d) => ({ ...d, strength: e.target.value }))}
        >
          {STRENGTH_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <select
          aria-label="Sort organizations"
          className={controlClass}
          value={sort}
          onChange={(e) =>
            navigate(
              { q, state, industry, source, strength, sort: e.target.value as SortKey, page: 1 },
              "replace",
            )
          }
        >
          {SORT_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      {hasFilters && (
        <div>
          <Button variant="ghost" size="sm" onClick={clearFilters}>
            Clear filters
          </Button>
        </div>
      )}

      {query.isPending && (
        <div className="space-y-2" role="status" aria-label="Loading organizations">
          {Array.from({ length: 6 }, (_, i) => (
            <div key={i} className="h-12 animate-pulse rounded-md bg-muted" />
          ))}
        </div>
      )}

      {query.isError && !(query.error instanceof ListError && query.error.status === 401) && (
        <div role="alert" className="rounded-lg border border-red-300 p-6 text-center">
          <p className="font-medium">Could not load organizations</p>
          <p className="mt-1 text-sm text-muted-foreground">{query.error.message}</p>
          <Button variant="outline" size="sm" className="mt-4" onClick={() => void query.refetch()}>
            Try again
          </Button>
        </div>
      )}

      {data && data.total === 0 && (
        <div className="rounded-lg border border-dashed p-12 text-center">
          <p className="font-medium">
            {hasFilters ? "No organizations match your filters" : "No organizations yet"}
          </p>
          <p className="mt-1 text-sm text-muted-foreground">
            {hasFilters
              ? "Try a different search or clear the filters."
              : "Organizations you add will appear here."}
          </p>
          {hasFilters && (
            <Button variant="outline" size="sm" className="mt-4" onClick={clearFilters}>
              Clear filters
            </Button>
          )}
        </div>
      )}

      {data && data.items.length > 0 && (
        <>
          <div
            className={cn(
              "overflow-x-auto rounded-lg border transition-opacity",
              query.isPlaceholderData && "opacity-60",
            )}
            aria-busy={query.isFetching}
          >
            <table className="w-full text-left text-sm">
              <thead className="border-b bg-muted/50 text-xs uppercase text-muted-foreground">
                <tr>
                  <th scope="col" className="px-4 py-3 font-medium">
                    Name
                  </th>
                  <th scope="col" className="px-4 py-3 font-medium">
                    Industry
                  </th>
                  <th scope="col" className="px-4 py-3 font-medium">
                    Location
                  </th>
                  <th scope="col" className="px-4 py-3 font-medium">
                    Phone
                  </th>
                  <th scope="col" className="px-4 py-3 font-medium">
                    Students
                  </th>
                  <th scope="col" className="px-4 py-3 font-medium">
                    Source
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {data.items.map((org) => (
                  <tr key={org.id}>
                    <td className="px-4 py-3">
                      <Link
                        href={`/organizations/${org.id}`}
                        className="font-medium hover:underline"
                      >
                        {org.name}
                      </Link>
                      {org.normalized_domain && (
                        <div className="text-xs text-muted-foreground">{org.normalized_domain}</div>
                      )}
                    </td>
                    <td className="px-4 py-3">{org.industry ?? "-"}</td>
                    <td className="px-4 py-3">{location(org)}</td>
                    <td className="whitespace-nowrap px-4 py-3">{org.phone_e164 ?? "-"}</td>
                    <td className="px-4 py-3">
                      {org.student_strength?.toLocaleString() ?? "Unknown"}
                    </td>
                    <td className="px-4 py-3">{org.source}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="flex items-center justify-between text-sm">
            <p className="text-muted-foreground" aria-live="polite">
              Showing {from}-{to} of {total}
            </p>
            <div className="flex items-center gap-2">
              <Button
                variant="outline"
                size="sm"
                disabled={page <= 1}
                onClick={() => goToPage(page - 1)}
              >
                <ChevronLeft /> Previous
              </Button>
              <span className="text-muted-foreground">
                Page {page} of {totalPages}
              </span>
              <Button
                variant="outline"
                size="sm"
                disabled={page >= totalPages}
                onClick={() => goToPage(page + 1)}
              >
                Next <ChevronRight />
              </Button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
