# ClientOS AI — Architecture

Living document. Created in subphase 1A from roadmap section 2; later subphases extend it (for example 1I documents the tenancy mixin).

## Repository layout

```
backend/     FastAPI app + ARQ worker (Python)
frontend/    Next.js dashboard (TypeScript)
infra/       docker-compose and local infrastructure
knowledge/   industry packs, company knowledge, objection pack (ingested into RAG)
docs/        roadmap, tracker, audit, architecture, setup guides
```

## Technology stack

Next.js, TypeScript, Tailwind, shadcn/ui · FastAPI · LangGraph · PostgreSQL · Redis (ARQ) · Qdrant.

## System overview

```mermaid
flowchart LR
    UI["Next.js dashboard"] -->|REST and WebSocket| API["FastAPI app"]
    API --> PG[("PostgreSQL")]
    API --> RD[("Redis")]
    RD --> WK["ARQ worker: jobs and LangGraph runs"]
    WK --> PG
    WK --> QD[("Qdrant")]
    WK --> LLM["LLM provider"]
    WK --> WEB["Web fetch and search"]
    API --> DISP["dispatch_message and send policy"]
    WK --> DISP
    DISP --> EM["Email provider"]
    DISP --> WA["WhatsApp Cloud API"]
    DISP --> VO["Voice provider (post-MVP)"]
    EM -->|webhooks| API
    WA -->|webhooks| API
```

## Architecture decisions

| # | Decision | What | Why |
|---|---|---|---|
| AD-1 | Modular monolith | One FastAPI application plus one ARQ worker; LangGraph runs inside them. No microservices. | No strong reason for services; simpler to run and debug. |
| AD-2 | Async end to end | Async SQLAlchemy, async HTTP clients, async jobs. | LLM, search and provider calls are I/O-bound. |
| AD-3 | Tenancy from day one | `workspaces`, `workspace_members` and a mandatory `workspace_id` on every business table (1I). | Retrofitting multi-tenant isolation later is risky and expensive. |
| AD-4 | Evidence and claim model | `research_claims` with status sourced, inferred, assumption, unverified, confirmed, rejected (3E). | Separating verified facts from assumptions becomes a data rule, not a prompt wish. |
| AD-5 | One active lead per organization | Pipeline stage lives on `leads`, not on `organizations`. | Avoids two competing state fields; client conversion keeps lead history. |
| AD-6 | Single send path | All outbound messages pass `dispatch_message()` and the send policy engine (8G). | Consent, frequency, quiet hours and opt-outs apply to every channel. |
| AD-7 | Approval required, draft-only AI | Outbound messages and AI replies need owner approval in the MVP. | Humans stay in control; autonomy can be raised per agent later (14C). |
| AD-8 | Agents first, LangGraph later | Phases 4-12 build agents as plain service functions with replay tests; Phase 13 wraps them in graphs. | Keeps graphs thin and debuggable. |
| AD-9 | ARQ for jobs | Redis-based async job runner instead of Celery. | Lighter on an 8GB laptop and native to async code. |
| AD-10 | Qdrant behind an interface | Vector store and embedding providers are replaceable (5A). | A pgvector adapter can replace Qdrant without touching callers. |
| AD-11 | Provider interfaces everywhere | LLM, embeddings, vector store, discovery, search, email, WhatsApp, voice. | Integrations must be replaceable. |
| AD-12 | Human-assisted channels | LinkedIn, website forms and cold WhatsApp become drafted tasks for the owner (10C, 17B, 17C). | These platforms restrict automated or unsolicited messaging. |
| AD-13 | Phase order | AI core (3) and knowledge base (5) before the builder; basic CRM (7) before outreach; voice and client management after the MVP. | Dependencies and MVP scope require it. |
| AD-14 | In-process domain events | Small dispatcher (`backend/app/core/events.py`, 1C) for organization.created, research.completed, message.received. | Later modules react without circular imports. |

## Development constraints

- Target laptop: 8GB RAM. Docker capped near 3GB; Postgres 512MB, Redis 128MB, Mailpit 64MB, Qdrant 768MB (from 5A). Backend, worker and Next.js run on the host. No local LLMs.
- Cost control: low-cost model in development, record-and-replay tests (3F), daily AI budget (3D), page cap (4D), discovery cost cap (2I).
- Safety: recipient allow-list in development (9A); WhatsApp and voice use fake providers until a subphase says otherwise.

## Tenancy (1I)

- Every business table adds `TenantScopedMixin` (`app/db/base.py`): a non-null, indexed `workspace_id` with a foreign key to `workspaces`.
- Never write `select(Model)` for a scoped table. Use `scoped_select(Model, workspace_id)` or `get_scoped(session, Model, id, workspace_id)` from `app/services/tenancy.py`. A row from another workspace behaves as not found.
- API routes get the caller's workspace from the `CurrentWorkspace` dependency (`app/api/deps.py`). It uses the `X-Workspace-Id` header when present, otherwise the user's first workspace, and always checks membership (403 otherwise).
- New users get a default workspace from `make create-user`. `make backfill-workspaces` fixes users created earlier.
- Roles and permissions come later (15A).

## Frontend authentication (1H)

The browser never calls `/auth/login` on the backend. Next route handlers (`frontend/src/app/api/auth/*`)
call FastAPI through `lib/api.ts` and store the JWT in an httpOnly, SameSite=Lax cookie
(`clientos_session`, Secure in production, lifetime equal to the token's `expires_in`).
`middleware.ts` redirects requests without the cookie to `/login`; the dashboard layout validates
the session against `GET /auth/me` on each full page load and clears invalid cookies via
`/api/auth/session-expired`. Logout clears the cookie. No token is stored in localStorage.

## Organization data model (2A)

`organizations` and `organization_contacts` are workspace-scoped (`TenantScopedMixin`). Organizations
carry normalized fields (`normalized_name`, `normalized_domain`, `phone_e164`) that later subphases
fill in; a partial unique index on `(workspace_id, normalized_domain) WHERE normalized_domain IS NOT NULL`
prevents duplicate domains inside one workspace while allowing the same domain in another workspace.
Contacts are deleted with their organization (`ON DELETE CASCADE`). `archived_at` is a soft-archive marker.

## Organization API (2B)

`/organizations` is workspace-scoped CRUD (list with `q`, `state`, `industry`, `source`, sort and
offset pagination; archive/unarchive; delete cascades to contacts) with contacts under
`/organizations/{id}/contacts`. All lookups go through `get_scoped`, so another workspace's id is a 404.
`services/normalization.py` derives `normalized_name`, `normalized_domain` (scheme and `www.` removed),
E.164 phone numbers (`phonenumbers`, default region from `DEFAULT_PHONE_REGION`) and lowercase emails;
invalid values return 422. A duplicate domain in one workspace returns 409 `duplicate_domain` (the unique
index is the guard; duplicate detection proper is 2F). `organization.created` and `organization.updated`
are published on the in-process dispatcher after the commit; `updated` carries the changed column names.

## Organizations list UI (2C)

`/organizations` renders `features/organizations/OrganizationsTable.tsx`, a TanStack Query table (provider in
`components/providers.tsx`, mounted in the dashboard layout). The browser calls the Next route handler
`/api/organizations`, which reads the httpOnly session cookie and forwards an allow-listed query string to
FastAPI (`GET /organizations`), so the token never reaches client JavaScript. Search, state, industry, source,
sort and page live in the URL (`history.replaceState` for filters, `pushState` for page changes), are
debounced by 300 ms, and survive a refresh. A 401 from the proxy sends the user to
`/api/auth/session-expired`.

## Organization forms and profile (2D)

`/organizations/new` and the Overview tab of `/organizations/[id]` share `OrganizationForm` (react-hook-form + zod).
Mutations go through `/api/organizations` and the catch-all `/api/organizations/[...path]`, both built on
`lib/proxy.ts`, which attaches the httpOnly session cookie as a bearer token and passes FastAPI's status and error
body through unchanged. `features/organizations/client.ts` maps server errors to fields: the backend's messages start
with the field name (Website, Phone, Email, Name) and `duplicate_domain` maps to Website; unmapped errors show at form
level. The profile has Overview, Contacts (add, edit, delete) and stub tabs for Research, Solutions, Communications
and Lead, plus archive and unarchive.
