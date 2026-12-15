# ClientOS AI — Architecture

Living document. Created in subphase 1A from roadmap section 2 and extended by every later subphase; it now covers phases 1 to 19 as built. The code is the final authority where the two differ.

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
index is the guard; likely duplicates are surfaced by 2F, see "Duplicate detection"). `organization.created` and `organization.updated`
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

## Duplicate detection (2F)

`services/duplicates.py` suggests likely duplicate organizations and never merges (merging is 2G). Signals:
same website domain (score 100), same E.164 phone (95), and a similar normalized name in the **same city**
(score = similarity, at or above `DUPLICATE_NAME_THRESHOLD`, default 90). Names are compared after
`normalize_name` plus joining runs of single letters ("a b c" equals "abc"), using the better of rapidfuzz
`ratio` and `token_sort_ratio`. Different cities never match on name alone. If either side has no city, only
near-identical names (98+) match and the score is capped at 75 with reason `same_name_city_unknown`. A match
carries every reason that applies, ordered by score. Archived organizations are included.

`DuplicateIndex` loads a lightweight snapshot of the workspace (one query) and buckets it by domain, phone and
city, so a 5000-row CSV costs one query rather than one per row. This is sized for thousands of organizations
per workspace; revisit with a trigram index if workspaces grow far beyond that.

Endpoints: `GET /organizations/{id}/duplicates`; `POST /organizations/check-duplicates` (name, website, phone,
city, optional `exclude_id` for an edit form; nothing is saved). `POST /organizations` returns the usual
organization plus a `duplicates` list; the organization is still created, and a failure of the check is logged
and never fails the create. The 409 `duplicate_domain` guard is unchanged. CSV preview rows carry
`possible_duplicates` and the preview a `possible_duplicates` count; flagged rows stay `valid` and are imported
on commit, whose job result adds `possible_duplicates` and `warnings`.

Settings: `DUPLICATE_NAME_THRESHOLD` (50-100) and `DUPLICATE_MAX_RESULTS`. Test fixtures:
`backend/tests/fixtures/duplicate_names.py` holds the must-match and must-not-match name pairs (documented in
the file); `tests/test_duplicates.py` fails whenever a pair changes side. The organization profile lists them
under "Possible duplicates" (2G). Merged organizations are left out of matching, and a surviving organization's
alias domains count as its own.

## Duplicate merge workflow (2G)

Merging is always an explicit request. `POST /organizations/{winner_id}/merge` with `{"loser_id", "fields"}`
keeps the winner and soft-deletes the loser: the loser row stays, read-only, with `merged_into_id` and
`merged_at` set. `fields` picks `winner` or `loser` per field (name, industry, website, phone_e164, country,
state, city, address, notes); a field left out keeps the winner's value unless that is blank. Both rows are
locked `FOR UPDATE` in id order. A merged organization is hidden from the list (`include_merged=true` shows it),
still readable by id, and every write to it returns 409 `organization_merged`. A winner of merges that are in
effect cannot be deleted (409 `has_merges`).

**Merge record.** `organization_merges` stores who merged, the field choices, the winner's changed columns
before and after, and per-table undo data from each handler. `POST /organizations/merges/{merge_id}/revert`
undoes a merge from that record alone. A winner column, or a field filled on a combined contact, is restored
only if it still holds the merged value; later edits are kept and returned in `conflicts`. A revert is refused
(409 `winner_merged`) when the winner was itself merged later: undo the later merge first.
`GET /organizations/{id}/merges` lists the history for either side. Events: `organization.merged`,
`organization.merge_reverted`.

**Merge registry.** `services/merge.py` holds one `MergeHandler` per table that references organizations
(an `organization_id` column or any foreign key to `organizations`). It moves the loser's rows to the winner
and returns JSON undo data. Built in: `organization_contacts` (contacts move; the same person, judged by
email, else phone, else name, is combined by filling blank fields and removing the duplicate) and
`organization_domain_aliases`. **A new table that points at organizations must call `register_merge_handler`**
from a module that `app.main` imports. `tests/test_merge_registry.py` fails in CI until it does.

**Alias domains.** `organization_domain_aliases` gives the winner the loser's domain, and its own previous
domain if it took the loser's website. The partial unique domain index skips merged rows, so the loser keeps
its domain for history. An alias domain counts as taken for create, update and CSV import (409
`duplicate_domain` or `exists`) and matches the winner in duplicate detection.

**UI.** The Overview tab shows "Possible duplicates", each opening a side-by-side merge dialog (pick the
survivor, then a value per differing field), and a "Merge history" with undo. A merged organization shows a
banner linking to the survivor, with undo, in place of the edit form; its contacts are read-only.

## Discovery provider contract (2H)

Discovery finds organizations that are not in the workspace yet. Every source sits behind one contract in
`app/integrations/discovery/base.py` (AD-11), so callers never know which provider ran.

**Input**: `schemas/discovery.py` `DiscoveryCriteria`: `industry` (required, "Education"), `location` (required,
free text, "Patna, Bihar, India"), `target_type` (optional, "private school"), `keywords` (up to 10, each at most
50 characters, trimmed and de-duplicated case-insensitively), `quantity` (1-100, default 20). Unknown fields are
rejected.

**Output**: `DiscoveryResult` holds `organizations: list[DiscoveredOrganization]` plus `calls_made`,
`estimated_cost_usd` and `truncated` for cost control. A `DiscoveredOrganization` carries raw organization fields
(name, industry, website, phone, address, city, state, country), `source` (the provider name), `source_ref` (the
provider's stable id, such as a Google place_id), optional `attribution` text the provider's terms require, and
`provider_category`.

**A provider must**: implement `async discover(criteria) -> DiscoveryResult`; return at most `quantity`
organizations, each with a unique, stable `source_ref` and `source` set to its name; never write to the
database (normalizing, de-duplicating and saving are the caller's job, 2J); report billable calls and estimated
cost, and set `truncated` when it stops early at a cap (2I); raise `DiscoveryError` with a message safe to show
the owner.

**Registry**: `register_provider(name, factory)`, where `factory(settings)` builds the provider, so API keys
come from settings only. `get_configured_provider(settings)` returns the one named by `DISCOVERY_PROVIDER`
(default `fake`, case-insensitive). An unknown name raises `UnknownProviderError`, which lists the registered
providers. Built-in providers are imported in `_load_builtin_providers()`; add real ones there.

**Fake provider**: `integrations/discovery/fake.py` is offline and free. The same criteria (ignoring case,
spacing and quantity) always give the same organizations, and a smaller quantity returns a prefix of a larger
one. Websites use the reserved `.example` domain.

**Runs**: `discovery_runs` (workspace-scoped) records the provider, the criteria as JSON, the status
(queued, running, succeeded, failed), the job id, who started it, the results count, calls, estimated cost,
`truncated`, the error, and its start and finish times. Creating and executing runs, and reviewing their
results, is 2J.

## Google Places discovery (2I)

`integrations/discovery/google_places.py` registers `google_places`. It sends one Places API (New) Text Search
(`POST /v1/places:searchText`, query `"<target type or industry> <keywords> in <location>"`, `regionCode` from
`DEFAULT_PHONE_REGION`) per page of up to 20, follows `nextPageToken` until it has `min(quantity,
DISCOVERY_MAX_RESULTS)` results or there are no more pages, skips permanently closed and repeated places, and maps
city, state and country from `addressComponents`. The field mask asks only for id, name, address, address
components, phones, website, primary type and business status. Every request, retries included, is charged to a
per-run `Budget` *before* it is sent; when the next one would pass `DISCOVERY_MAX_COST_USD` the run stops with
`truncated=True`. `get_place(place_id)` fetches fresh details for one stored id. The API key is read from
`GOOGLE_PLACES_API_KEY` only and sent as a header. Cost settings, terms-of-service limits on caching (only
`place_id` may be stored indefinitely) and the manual test are in `docs/DISCOVERY_SETUP.md`. Tests use
`httpx.MockTransport`; nothing in CI calls Google. `make discover` runs one search from the command line.

## Discovery runs (2J)

`POST /discovery/runs` takes `DiscoveryCriteria`, checks that the configured provider can be built (400
`discovery_unavailable`, for example when `GOOGLE_PLACES_API_KEY` is missing), allows one active run per
workspace (409 `discovery_running`), records a `discovery_runs` row and queues a `discover_organizations` job
with **`max_tries=1`**: a retry would pay for the provider call again. `GET /discovery/runs` lists recent runs,
and `GET /discovery/runs/{id}` adds per-result outcomes.

`services/discovery.py` `execute_run` calls the provider once, then classifies every result:

- **duplicate**: same `source_ref` as an organization from an earlier run; a website domain owned through a
  merge alias; any 2F signal from `DuplicateIndex` (domain, phone, similar name in the same city); or the
  unique domain index at insert time. Results are also added to the index as they are inserted, so one run
  never inserts the same place twice.
- **invalid**: the name does not normalize. A website or phone that does not normalize is dropped and the
  result is kept.
- **created**: inserted with `source="discovery"`, `source_ref="<provider>:<provider id>"`, and the provider's
  attribution in `notes`; publishes `organization.created`.

The run stores the found/created/duplicate/invalid counts, calls and estimated cost, and `stop_reason`
(`quantity_reached`, `no_more_results`, or `cost_cap` when the provider stopped at `DISCOVERY_MAX_COST_USD`).
The API adds a readable `status_message`, such as "Stopped early at the cost cap after 2 calls (~$0.07). …".
A `DiscoveryError` is shown as the run's error. Any other exception shows "Unexpected error (Type)" with
details in the log. A run whose job failed outside the handler (a worker crash) is reported as failed rather
than running forever, and does not block a new run.

UI: **Discover** on the Organizations page opens a dialog with the criteria form, recent runs (polled while one
is active, with a progress bar and status message), and per-result outcomes linking to the created or existing
organization. Google results show "Data from Google Maps".

**Stored Google fields**: results are saved as ordinary organization records (name, address, city, state,
country, website, phone, plus `place_id` in `source_ref`). This is the default until the owner reviews the
Places terms (see `docs/DISCOVERY_SETUP.md`, section 3); restricting it means changing
`organization_columns` in `services/discovery.py`.

## LLM provider layer (3A)

`app/integrations/llm/base.py` defines `LLMClient.generate(messages, *, tier, max_tokens, temperature) ->
LLMResponse`. `Message` has a role (system, user, assistant) and content. `LLMResponse` carries `text`,
`provider`, `model`, `tier`, `usage` (input and output tokens), `cost_usd` (`None` when the model has no
configured price), `finish_reason`, `attempts`, `latency_ms` and `request_id`. Callers choose a **tier**
(`fast` or `smart`); `LLM_MODEL_FAST` and `LLM_MODEL_SMART` map tiers to models, and `LLM_PROVIDER` picks the
adapter through `get_llm_client(settings)`, so switching provider or model is configuration only. Errors are
`LLMError`, with `LLMConfigError` (unknown provider, missing or rejected key, unknown model) and
`LLMUnavailable` (retries exhausted).

Adapters: `fake` (default; scripted replies, exceptions or callables, records every call, word-count usage) and
`groq` (OpenAI-compatible Chat Completions over httpx; retries 429 using `retry-after`, 498, 5xx, timeouts and
connection errors with exponential backoff). Logs record model, tier, status, tokens and latency, never the API
key or prompt text. Setup, prices and the manual check are in `docs/LLM_SETUP.md`; `make llm-smoke` sends one
prompt. Structured output (3B), prompts (3C) and per-call logging with budgets (3D) build on this.

## Structured output (3B)

`app/integrations/llm/structured.py` `run_structured(client, Schema, messages, *, tier, max_tokens,
temperature=0, max_repairs=2)` returns `StructuredResult[Schema]`: `value` (validated), `attempts`,
`raw_outputs` (every raw reply, kept for debugging), `responses`, and the summed `usage` and `cost_usd`.

- A system message asks for one JSON object matching `Schema.model_json_schema()`, and the call passes
  `json_mode=True` (Groq: `response_format={"type": "json_object"}`; the fake ignores it).
- Replies are parsed leniently (code fences and surrounding text are stripped), then validated with Pydantic.
- On failure, the invalid reply plus the exact errors (`field.path: message`, up to 10) are sent back as a repair
  request. A reply cut off at `max_tokens` also gets "keep it shorter". Groq's own `json_validate_failed` 400 is
  surfaced as `LLMInvalidJSON` with the rejected text, and is repaired the same way.
- **Retry cap**: at most `MAX_REPAIRS = 2` repairs (3 calls); `max_repairs` above 2 is rejected.
- Errors: `LLMOutputInvalid` (still invalid after the repairs; carries `raw_outputs` and `errors`) and
  `LLMRefused` (the model replied `{"refusal": "..."}` or a content filter stopped it; no repairs are tried).
  A schema that has its own `refusal` field is not treated as refusing. Provider errors from 3A pass through.

## Prompt registry (3C)

Prompts are files: `backend/app/prompts/<name>/v<N>.md` (name: lowercase letters, digits, `_`; N ≥ 1).
**A version is never edited once an agent uses it**; changes go in `v<N+1>.md` and the agent's pin is moved, so
old runs stay reproducible. Each file has front matter, then a Jinja2 template:

```
---
description: What the prompt is for.
variables: organization, focus_areas
---
System text (optional).
--- user ---
User text using {{ organization.name }} ...
```

- `variables` must equal the top-level names the template uses; loading fails otherwise. `render()` fails on a
  missing or extra variable. `StrictUndefined` also fails on a missing attribute or key inside one, so optional
  values must be passed explicitly (for example `None`).
- `--- user ---` (once at most) splits the system part from the user part; without it everything is the user
  part. `RenderedPrompt.messages()` gives `[system?, user]` for `LLMClient.generate` / `run_structured`.
- Templates run in Jinja2's sandbox with `autoescape` off (the output is plain text for a model).
- Callers pin a version: `get_prompt("example", 1)`. There is no implicit "latest"; `latest_version()` exists
  for tooling. `Prompt.hash` is the SHA-256 of the file with line endings normalized; 3D records it with every
  LLM call.
- Tests: `tests/test_prompts.py` loads every prompt in the repo (so a broken file fails CI) and compares golden
  renders in `tests/golden/prompts/`. A golden that changes means a new version file is needed, not an edit.
  `app/prompts/example/v1.md` shows the convention and is not used by any agent.

## Agent execution logging and budgets (3D)

Every agent run goes through `services/agent_tracking.py`:

```python
async with track_execution(workspace_id, "org_summary", prompt=rendered,
                           entity=("organization", org.id), parent_id=None) as run:
    llm = run.llm(get_llm_client(settings))          # counts and budget-checks every call
    result = await run_structured(llm, Summary, rendered.messages())
```

- `agent_executions` (workspace-scoped) records one row per run: `agent`; `prompt_name`, `prompt_version`,
  `prompt_hash` (3C); `provider`, `model`, `tier`; `status` (`running`, `succeeded`, `failed`, `blocked`);
  `llm_calls` (repair attempts included), `input_tokens`, `output_tokens`, `cost_usd`, `cost_known`;
  `latency_ms`, `error_type`, `error`; `entity_type` and `entity_id` (deliberately not a foreign key, so audit
  rows outlive and do not follow their subject); `parent_id` for sub-runs; `started_at`, `finished_at`.
- The row is written as `running` when the block starts and completed when it ends. On an exception it is
  `failed` with the error type and message, and the exception propagates unchanged.
- Rows are written through their own sessions (`session_factory`, default the app's sessionmaker), never the
  caller's, so the audit trail survives when the agent's own work is rolled back.
- **Budget**: `WORKSPACE_DAILY_AI_BUDGET` (USD, default 1.00, `0` blocks everything). Before the block and
  before each call, the workspace's spend for the current UTC day plus this run's spend so far is compared with
  the cap. At or over it, `BudgetExceeded` is raised: a run refused at the start is stored as `blocked` (no
  calls); one stopped midway is `failed` with `error_type="BudgetExceeded"`. Calls to models without a
  configured price count as 0 and set `cost_known=False`. Concurrent runs can overshoot by the calls already in
  flight.
- `GET /agent-executions` lists runs newest first, filtered by `agent`, `status`, `entity_type`, `entity_id`,
  `parent_id` and `since`, with paging and the workspace's `spent_today_usd` and `daily_budget_usd`. The UI is
  13F.

## Evidence and claims (3E)

Research facts are stored as `research_claims` (workspace-scoped), one statement each, so "fact versus
assumption" is a data rule rather than a prompt instruction.

- Fields: `subject_type` + `subject_id` (for example `organization`; not a foreign key), `claim_text`, `category`
  (lowercase `snake_case`), `status`, `machine_status`, `confidence` (0 to 1), `source_url`, `source_excerpt`,
  `execution_id` (the 3D run that produced it), `reviewed_by_id`, `reviewed_at`, `edited`.
- **Status rules**

  | Status | Set by | Meaning |
  | --- | --- | --- |
  | `sourced` | agent | Stated by a public source; **requires `source_url`**. |
  | `inferred` | agent | Derived from sourced facts (a source URL is optional). |
  | `assumption` | agent | Plausible but unchecked. |
  | `unverified` | agent | Stated somewhere without a usable source. |
  | `confirmed` | user only | A person checked it. |
  | `rejected` | user only | A person ruled it out. |

  A claim without a source must be `inferred`, `assumption` or `unverified`. Agents output
  `schemas/claims.py::Claim` (or `ClaimList` for `run_structured`), whose status can only be one of the four
  agent statuses; `services/claims.record_claims` re-validates every claim before storing it.
  `machine_status` keeps the agent's status; `confirmed` and `rejected` are reachable only through
  `PATCH /claims/{id}` by an authenticated user, which records `reviewed_by_id` and `reviewed_at`.
  `{"status": "reopen"}` drops the review and restores `machine_status`. Editing `claim_text` or `category` sets
  `edited`, because the source no longer vouches for the exact wording; the status is unchanged.
- The same rules are database CHECK constraints: known statuses, `sourced` needs `source_url`,
  `status` equals `machine_status` unless it is a review status, review statuses exist exactly when
  `reviewed_at` is set, and `confidence` lies in 0 to 1.
- `GET /claims` filters by `subject_type`, `subject_id`, `status` (repeatable), `category` and `execution_id`,
  ordered by category. Claims about an organization follow a merge to the winner and move back on undo
  (`ClaimsMergeHandler`). Extraction is 4C and the review UI 4G.

## Agent test harness (3F)

Every agent is tested and evaluated the same way, offline by default.

- **Sample organizations**: `backend/tests/fixtures/orgs/<slug>/` holds `org.json` (the organization, the
  `expected` facts with the page each is on, and `absent` items that must not be claimed) and `pages/*.txt`
  (saved page text, `index.txt` is `/`). There are three fictional organizations on `.example` domains: a private
  school, a YouTube channel and a small clinic. Load them with `tests.helpers.orgs.load_org(slug)` or `all_orgs()`.
  `tests/test_harness.py` checks every fixture is complete and that each expected phrase is really on its page.
- **Scripted LLM**: `tests.helpers.fake_llm.scripted("reply", SomeError(...), callable)` is a `FakeLLMClient`.
  Use it for agent logic: repairs, refusals, provider errors, budgets.
- **Record and replay**: `ReplayLLMClient` stores real requests and replies in a JSON cassette and answers from
  it later. A request is keyed by a hash of its messages, tier, max tokens, temperature and JSON mode, so changing
  a prompt makes replay fail with `CassetteMiss` until the cassette is re-recorded. Identical requests replay in
  order, and provider errors (`LLMError` subclasses, including `LLMInvalidJSON` with its raw output) replay too.
  Cassettes hold prompts and replies only, never keys, and are recorded from fixture data only.
- **Per-agent test convention** (Phase 4 onwards):
  - logic tests use `scripted(...)`;
  - behaviour on real model output uses the `llm_cassette("<agent>/<case>")` fixture, which replays
    `tests/fixtures/llm/<agent>/<case>.json`; `make test-record k=<test>` (or `pytest --record`) re-records with
    the real `LLM_PROVIDER`, which costs money, and the new cassette is reviewed and committed;
  - an eval suite in `backend/evals/suites/<agent>.py` scores the agent on the sample organizations.
- **Evals**: a suite module defines `SUITE = EvalSuite(name, description, cases)`. Each `EvalCase` names a
  fixture, an async `run(llm, org)`, a `score(output, org)` returning named checks, and `fake_replies(org)`.
  `make eval` runs every suite with the fake provider (testing the harness and scoring, not a model);
  `make eval p=groq` measures a real model; `record=1` saves cassettes to `backend/evals/cassettes/` and
  `p=replay` reruns them offline; `s=<suite>` picks one suite and `min=0.8` fails below a score. Reports go to
  `backend/evals/reports/<time>-<provider>.md` and `.json` (git-ignored) with each case's score, failed checks,
  calls, tokens and cost. `example_claims` is an example suite (prompt `example_claims` v1) that extracts claims
  and checks every expected fact is found as a sourced claim from the right page, every quoted excerpt is really
  on its page, and nothing listed as absent is claimed.

## Web fetch tool (4A)

`app/integrations/web/` fetches public pages for research: `await get_web_fetcher().fetch_page(url)` returns
`PageContent` (normalized `url`, `final_url`, `title`, clean `text`, `links`, `content_hash`, `from_cache`) or
raises `FetchError` with a stable `code`: `invalid_url`, `blocked_scheme`, `blocked_port`, `blocked_address`,
`dns_error`, `robots_disallowed`, `timeout`, `too_large`, `too_many_redirects`, `http_error`,
`unsupported_content_type` or `network_error`. One fetcher per process holds the robots.txt cache and rate limits.

- **SSRF guard** (`safety.py`), applied to every request including each redirect hop and robots.txt:
  - only `http`/`https` on `WEB_FETCH_ALLOWED_PORTS` (default 80, 443), no credentials in the URL;
  - every address the host resolves to must be public: loopback, private, link-local (including cloud metadata
    `169.254.169.254`), carrier-grade NAT, multicast, reserved and IPv4-mapped forms are refused;
  - the fetcher connects to the address it checked and sends the hostname as `Host` and TLS SNI (certificates are
    still verified for the hostname), so a DNS change between check and connect cannot redirect it;
  - environment proxies are ignored (`trust_env=False`); redirects are followed by hand, at most
    `WEB_FETCH_MAX_REDIRECTS`.
  - `WEB_FETCH_ALLOW_PRIVATE_NETWORKS` exists only for the local test server and is refused in production.
- **robots.txt**: honoured for `WEB_FETCH_USER_AGENT` (a descriptive bot name; add a contact URL), cached per origin
  for an hour. Per RFC 9309, a 4xx robots.txt allows everything; a 5xx or unreachable one disallows everything.
- **Limits** (all configurable): `WEB_FETCH_TIMEOUT_SECONDS` for the whole fetch including redirects,
  `WEB_FETCH_MAX_BYTES` of decoded body (gzip is counted after decoding), and `WEB_FETCH_MIN_INTERVAL_SECONDS`
  between requests to one host, raised by a site's `Crawl-delay` up to 30 s. The rate limit is per process.
- **Extraction** (`extract.py`): only HTML and plain text with a 2xx final status. trafilatura gives the main
  text without navigation and boilerplate; for very short pages, where it returns almost nothing, the whole body
  text (without scripts and styles) is used. The title comes from `<title>`; links are absolute `http(s)` URLs
  without fragments, deduplicated, at most 300, flagged `internal` when on the same site (ignoring `www.`).
  JavaScript is not run.
- **Cache**: `fetched_pages`, unique by normalized URL, upserted on every successful fetch; failures are not cached.
  A page younger than `WEB_FETCH_CACHE_TTL_HOURS` (default 168) is served from the cache; `max_age=` and
  `force=True` override it. The table is **not workspace-scoped** on purpose: it holds only public page content,
  shared by all workspaces; which workspace used a page is recorded by the research run (4D).
- `make fetch u=<url>` fetches one page with the real settings and prints what was extracted.
- Tests run against a local HTTP fixture server (`tests/db/test_web_fetch.py`) and a mocked transport for the
  redirect-to-metadata case; the SSRF rules are unit-tested in `tests/test_web_safety.py`.

## Search tool (4B)

`app/integrations/search/` finds pages through a web search API behind the `SearchProvider` contract (AD-11):
`await provider.search(SearchQuery(text, max_results, include_domains))` returns a `SearchResponse` with ranked
`SearchHit`s (`url`, `title`, `snippet`, `rank`, `score`), `calls_made` and `estimated_cost_usd`, or raises
`SearchError` with an owner-safe message. Providers register by name; `SEARCH_PROVIDER` picks one.

- **Providers**: `fake` (default; deterministic `.example` URLs, or scripted responses in tests, no network, no cost)
  and `tavily` (basic search, key only from `TAVILY_API_KEY` sent as a bearer header, retries 429 and 5xx with
  backoff, readable messages for 401 and the 432/433 plan limits). Setup, costs and the manual check are in
  `docs/SEARCH_SETUP.md`.
- **Call counting**: `SearchRun` wraps a provider for one run, adds up `calls_made` (retries and failed requests
  included) and estimated cost, keeps the queries sent, and raises `SearchCapReached` before a query once
  `SEARCH_MAX_CALLS_PER_RUN` is used.
- **`services/org_search.find_org_pages(org, provider)`** builds queries from the organization's name and city
  (state or country when there is no city): with a known website, its own domain first (`include_domains`), then
  `"Name" City`; without one, `"Name" City` then `"Name" City official website`. Results are de-duplicated by a
  canonical URL (no `www.`, fragment, tracking parameters or trailing slash) and labelled `own_site` (the known
  domain, or one *inferred* from a result whose domain matches the name's distinctive words or initials),
  `directory` (a fixed list of directory, social, map, job and registry sites) or `other`, own pages first. The
  inferred domain is only reported, never saved: the owner confirms it. It stops early once enough own pages are
  found; one failed query does not end the run unless every query failed. It neither fetches pages (4A) nor writes
  to the database; the research pipeline (4D) records which run used which URLs.
- `make search q="Name" c=City [w=site] [p=tavily]` runs it with the real settings and prints the candidates.
- Tests: `tests/test_search.py` (fake, `SearchRun`, Tavily through a mocked transport, ranking and inference).

## Page claim extraction (4C)

`app/agents/org_research/extract.py` is the Org Research Agent's core: `extract_page_claims(llm, OrgBrief, PageInput)`
turns the text of one page into `Claim`s (3E). Prompt `org_research` v1; output `PageExtractionOutput`, a list of
`{claim, category, excerpt, confidence}` with one of twelve categories (identity, services, departments, contact,
location, digital_tools, size, audience, people, affiliation, history, operations).

- The model only quotes; the agent sets `source_url` (the page) and the status after a **post-check**: the excerpt must
  literally appear in the page text (case, whitespace and typographic quotes and dashes ignored, nothing else) and be at
  least 8 characters, and every email address and phone number in the claim text must be on the page (a phone matches
  on its last 8 digits). A claim that passes is `sourced`; one that fails is kept as `unverified`, confidence capped at
  0.3, with the invented excerpt dropped so it is never shown as a quote.
- Only the first `RESEARCH_PAGE_MAX_CHARS` (12,000) characters go to the model; excerpts are checked against the whole
  text. The same fact twice on one page is kept once. An empty page makes no call.
- `run_page_extraction(...)` runs one page as a tracked execution (agent `org_research.extract`, 3D) and stores its
  claims linked to the execution.
- Tests: `tests/test_org_research_extract.py` (post-check rules with scripted replies, and a replay of the sample school,
  cassette `tests/fixtures/llm/org_research/extract_sunrise_public_school.json`), `tests/db/test_org_research_extract_db.py`
  (tracking). Eval suite `org_research_extract`. **The cassette was seeded from hand-written replies through the fake
  provider** because no real model key was set; re-record it with `make test-record k=test_replayed_school` once
  `LLM_PROVIDER` names a real provider, review the diff and commit it.

## Research pipeline (4D)

`app/services/research.py` runs one bounded research run for one organization; `jobs/research_organization.py` is its
background job (`research_organization`, `max_tries=1` so a retry never pays twice). Tables: `organization_research`
(one row per run, never overwritten) and `organization_profiles` (one per organization, pointing at the latest run).
`research_claims.research_id` links each claim to the run that found it.

- **Where**: the organization's website domain, or else one inferred by the search tool (4B), recorded as
  `domain_source="search"` with a warning for the owner. No domain at all fails the run with a clear message.
- **Which pages**: the start page first, then candidates from its internal links and the search tool's own-site results,
  same domain only, scored by words in the path and link text (about and contact 50; services, courses, admissions 40;
  departments, doctors, fees 30; news and blog 10; minus 10 per path level below two). Files, login, cart, legal and
  feed pages are skipped. At most `RESEARCH_MAX_PAGES` (8) pages are tried; failed fetches count.
- **Failures**: a page that cannot be fetched (any `FetchError`), redirects off the site, or fails extraction is recorded
  on the run with its error and the run goes on. Running out of the daily AI budget stops the run with
  `stop_reason="budget"`, keeping what was found. The run fails only when no page could be read, the domain is unknown,
  or on an unexpected error (logged; the run shows a generic message).
- **Merging**: claims from different pages are one claim when they share a contact value (email, or phone by its last 10
  digits), or the same category and text, or the same category and excerpt; the kept copy is sourced before unverified,
  then the higher confidence, then the earlier page. Counts are on the run (`claims_found`, `claims_merged`,
  `claims_demoted`).
- **Re-runs**: every run is a new row and older runs and their claims stay. A claim a user confirmed or rejected earlier is
  not stored again when found again (`claims_kept_reviewed`), so reviews survive and rejected claims do not come back.
  The organization's **current claims** are those of the latest successful run, every reviewed claim, and claims that
  did not come from a run (`services.research.current_claims`).
- **Steps** registered with `register_research_step` run after the claims are stored: validation (4F, order 10),
  classification (4E, 20) and confidence (4F, 30). A step failing with an LLM error becomes a run warning.
- **Tracking and cost**: the run is a parent agent execution (`org_research`); every page, classification and validation
  call is a child execution. The run records pages tried, read and failed, search calls and cost, LLM calls and cost
  (`cost_known=False` if a model had no price). On finishing, success or failure, it publishes `research.completed`
  with workspace, organization, run id, status, claims and pages read.
- **Merges**: runs follow the winner of an organization merge; the loser's profile moves only when the winner has none.
  Both move back on undo.
- **API** (`app/api/research.py`, all under `/organizations/{id}/research`): `POST` starts a run (409 while one is
  active or for a merged organization; 400 when the LLM provider is not configured), `GET` is the overview (profile,
  latest and active run with progress and a status message, counts), `GET /runs`, `GET /runs/{run_id}` (with pages),
  `GET /claims` (current claims). A run whose job failed outside the handler shows as failed.
- Tests: `tests/db/test_research_pipeline.py` against a fake site (`tests/helpers/research.SiteFetcher`) and scripted
  extraction replies.

## Industry classification and context summary (4E)

`knowledge/taxonomy.yaml` lists industries and sub-industries (education, healthcare, media and creators, retail,
hospitality, professional services, fitness and beauty, manufacturing, non-profit, government, finance, and the
required `unknown`); `app/services/taxonomy.py` loads and checks it (unique lowercase ids, `unknown` present, no
sub-industries under it). Ids are stored, so renaming one needs a data migration.

`app/agents/org_research/classify.py` (prompt `org_research_classify` v1, agent `org_research.classify`) reads the
organization's current claims that are sourced, inferred or confirmed and not flagged by validation, numbered, and
returns an industry and sub-industry with confidence and cited claims, a size range with unit, digital-maturity signals
(`digital` or `manual`, each cited) and maturity (low, medium, high, unknown), and a summary in two parts:

- **Known**: points that cite claims. A point whose citations do not name a usable claim is moved to Assumed.
- **Assumed**: points with the reason they are only assumptions. They are also stored as `assumption` claims
  (category `context`) of the run, so they can be reviewed like any claim.

Post-checks: an industry outside the taxonomy, without a cited claim, or below confidence 0.5 becomes `unknown`; a
sub-industry must belong to the industry; a size range needs `min <= max`, and without a citation its basis is
`assumed` and confidence at most 0.3; maturity without cited signals is `unknown`. With fewer than
`RESEARCH_CLASSIFY_MIN_CLAIMS` (3) usable claims no model is called: the profile says `unknown` with a note. Results go to
`organization_profiles` (industry, sub_industry, industry_confidence, size_min/max/unit/basis/confidence, evidence claim
ids, digital_maturity and signals, summary_known, summary_assumed, classification_note, classified_at). The
organization's own `industry` field is never overwritten.

Tests: `tests/test_org_research_classify.py` (taxonomy, post-checks, insufficient data, and a replay of the sample school,
cassette `tests/fixtures/llm/org_research/classify_sunrise_public_school.json`, **also seeded from a hand-written reply**;
re-record with `make test-record k=test_replayed_school_classifies`), plus pipeline tests in
`tests/db/test_research_validation.py`. Eval suite `org_research_classify`.

## Research validation and uncertainty (4F)

`app/services/research_validation.py` adds two pipeline steps and the review helpers.

- **Flags** (`research_claims.flags`, a list of `{code, message, related}`) are written on the run's claims and never
  change a status; they ask a person to look. Claims a user already reviewed are compared against but never flagged.
  - Deterministic: `excerpt_missing` (a sourced excerpt is no longer in the cached page text), `invalid_email`,
    `invalid_phone` (checked with `phonenumbers` in `DEFAULT_PHONE_REGION`).
  - Contradiction rules: `conflicting_phone` (more than one phone number: all are flagged, each pointing at the others),
    `differs_from_record` (the organization's saved phone is not among those found), `conflicting_year` (different
    founding years), `conflicting_size` (counts of one unit more than 25% apart).
  - Model check (when `RESEARCH_LLM_CONTRADICTION_CHECK` is on and there are at least two claims): one call per run,
    prompt `org_research_validate` v1, agent `org_research.validate`, returns groups of claim numbers that cannot all be
    true (`contradiction`). If it fails, the rule flags still stand and the run gets a warning.
- **Profile issues and confidence**: `issues` lists `site_unreachable`, `domain_inferred`, `no_sourced_claims` and
  `industry_unknown`. `confidence` (0 to 1) is `0.6 * evidence + 0.4 * coverage`: evidence is the mean weight of the
  non-rejected claims (confirmed 1.0, sourced 0.8, inferred 0.4, assumption 0.15, unverified 0.1; sourced and inferred
  scaled by their confidence; halved when flagged and unreviewed), coverage is sourced or confirmed claims out of 8;
  then times 0.7, 0.8, 0.85 or 0.5 for the issues above and 0.95 per flagged claim (not below 0.75). It is recomputed
  after every review.
- **Needs confirmation**: current claims not yet reviewed that are flagged, unverified, an assumption, inferred, or below
  60% confidence, flagged ones first, each with its reasons: `GET /organizations/{id}/research/needs-confirmation`.
- **Review**: `PATCH /organizations/{id}/research/claims/{claim_id}` with `{"status": "confirmed" | "rejected" |
  "reopen"}` and/or `{"claim_text": ...}` (the 3E rules: only a user confirms or rejects, editing marks `edited`).
  Confirmed and rejected claims survive re-runs (4D). `POST /organizations/{id}/research` re-runs.
- **Staleness**: the overview's `profile.stale` is true when research is older than `RESEARCH_STALE_AFTER_DAYS` (30).
- Tests: `tests/db/test_research_validation.py`.

## Research UI (4G)

The organization profile's **Research** tab (`frontend/src/features/research/ResearchTab.tsx`, client in
`research-client.ts`, through the existing `/api/organizations/...` proxy):

- a run button (disabled while a run is active and for merged organizations) with live status and progress, polled every
  1.5 s while a run is active (until 12D brings push updates); a failed last run, run warnings and a stale banner;
- the profile: industry with sub-industry and confidence, size range (marked "estimate" when assumed), digital maturity
  and its signals, research confidence, issues, and the Known and Assumed summary side by side;
- claims grouped by status with badges (Sourced, Inferred, Assumption, Unverified, Confirmed, Rejected), category,
  confidence, the source excerpt and a link to the page, the reasons a claim needs confirmation, and Confirm, Reject,
  Reopen and Edit controls; a filter shows only claims needing confirmation;
- run history, each run expandable to its pages (read, failed or skipped, with claims found or the error).

## Vector store and embeddings (5A)

Two provider interfaces, each with a registry like the LLM and search layers (AD-11):

- `app/integrations/embeddings/`: `EmbeddingProvider.embed(texts, kind="document"|"query")` returns one vector per text
  of `dimensions` length, with tokens and an estimated cost; failures raise `EmbeddingError` with a safe message.
  Adapters: `fake` (default; hashed bag of words, deterministic, offline) and `openai` (any OpenAI-compatible
  `/embeddings` API; batches of `EMBEDDING_BATCH_SIZE`, retries 429 and 5xx with backoff and `Retry-After`, checks
  every vector's length). Picked by `EMBEDDING_PROVIDER`.
- `app/integrations/vector/`: `VectorStore` with `ensure_collection`, `upsert`, `search`, `count`, `delete` and
  `set_payload`. Adapters: `qdrant` (default; REST via httpx, `QDRANT_URL`) and `memory` (in-process, tests). Picked by
  `VECTOR_STORE`.
- **Tenant filtering**: every call takes a `workspace_id` (a UUID, or `ValueError`). `upsert` writes it into each
  payload, overwriting any value the caller set; `search`, `count`, `delete` and `set_payload` always add
  `workspace_id == <id>` to the filter, refuse a caller filter on `workspace_id`, and `delete` and `set_payload` refuse
  an empty filter. The Qdrant adapter also drops any hit whose payload names another workspace. In Qdrant,
  `workspace_id` is a keyword index marked `is_tenant`, so each workspace's points are stored together.
- **Filters** map a payload key to a value or a list (any of them); `None` in a list also matches a missing key.
- **Collection naming**: `<VECTOR_COLLECTION_PREFIX>_<purpose>_<model>_<dimensions>`, lowercase with `_`, e.g.
  `clientos_knowledge_text_embedding_3_small_1536`. One collection per purpose and embedding model holds every
  workspace (filtered as above). A different model or size gives a different collection, so vectors from two models are
  never compared; documents are then reindexed (5B). Collections use cosine distance and keyword indexes on
  `document_id`, `doc_type` and `industry`, and a bool index on `approved`.
- Local Qdrant: `infra/docker-compose.yml`, `mem_limit: 768m`; memory measured in `docs/KNOWLEDGE_SETUP.md`.
- Tests: `tests/test_vector_store.py` runs every contract test on both the memory store and a real Qdrant (skipped
  locally when Qdrant is down, required in CI, which runs Qdrant as a service), plus the OpenAI adapter against a
  mocked transport.

## Knowledge document ingestion (5B)

Table `knowledge_documents` (`app/models/knowledge_document.py`): title, `doc_type` (company_profile, services,
pricing_policy, security_privacy, faq, capabilities, case_study, industry_notes, other), optional taxonomy `industry`,
source (`upload` or `company_file` with its `source_path`), file name and format, the **extracted text**, its sha256,
`version`, indexing state (`status` pending, indexing, indexed or failed; `error`; `job_id`; `collection`,
`embedding_model`, `chunk_count`, `indexed_version`, `indexed_at`, embedding tokens and cost) and approval (`approved`,
`approved_by_id`, `approved_at`).

- **Files** (`services/knowledge_files.py`): `.md`/`.markdown`, `.txt` (UTF-8, or UTF-16 with a BOM) and `.pdf` with a
  text layer (pypdf, page by page, up to 300 pages). Scanned, encrypted, damaged, binary and empty files are refused
  with a clear message. At most `KNOWLEDGE_MAX_UPLOAD_BYTES` (5 MB). Only the text is stored, so reindexing never needs
  the file again.
- **Chunking** (`services/chunking.py`): Markdown is cut into sections at headings (not inside code fences); each chunk
  stays in one section and carries its heading path ("FAQ > How long does onboarding take?"). Paragraphs are packed up
  to `KNOWLEDGE_CHUNK_CHARS` (1,200); longer ones split at sentences, then spaces; chunks after the first in a section
  start with the previous chunk's last `KNOWLEDGE_CHUNK_OVERLAP` (150) characters. Text files are one section; PDFs one
  section per page ("Page 3"). The embedded text is title, heading path and body. Deterministic.
- **Ingestion** (`services/knowledge.ingest_document`, job `ingest_document`): chunk, embed, upsert. Point ids are
  `uuid5(document id, chunk position)`, so ingesting again overwrites the same points; chunks beyond the new count, and
  every point in a collection no longer used, are deleted. Re-ingesting is idempotent. Each payload has `document_id`,
  `doc_type`, `industry`, `approved`, `version`, `ordinal`, `heading`, `title`, `text` and `content_hash`. After
  indexing, `approved` in the payload is set again from Postgres, in case it changed meanwhile. Embedding or store
  failures are retried by the job runner; after the last attempt, or when the providers are not configured, the
  document is `failed` with the reason. A job whose document changed version since it was queued does nothing.
- **Approval**: only approved documents are searchable. Approving writes the payload first, then Postgres, so a store
  failure changes nothing (503). Replacing a document's text (company files) bumps `version` and clears the approval.
- **Delete** removes the vectors first, then the row; if the store is down nothing is deleted (503).
- **API** (`app/api/knowledge.py`, all workspace-scoped): `GET /knowledge/config` (provider, model, collection,
  whether it is usable and why not, limits, document types, industries), `GET /knowledge/documents`, `POST
  /knowledge/documents` (multipart `file`, `doc_type`, optional `title` and `industry`; 202, queues indexing; 400 when
  the providers are not configured, 413 too large, 422 bad file, type or industry), `GET /knowledge/documents/{id}`
  (with text), `POST /knowledge/documents/{id}/reindex` (409 while indexing), `POST /knowledge/documents/{id}/approval`
  `{"approved": bool}`, `DELETE /knowledge/documents/{id}`. Each document reports `searchable` (approved and indexed at
  its current version) and `needs_reindex` (indexed at an older version or with another embedding model). A document
  whose job failed outside the handler shows as failed.
- Tests: `tests/test_chunking.py`, `tests/db/test_knowledge.py` (service tests on the memory store and real Qdrant, API
  tests on the memory store).

## Retrieval API (5C)

`app/services/retrieval.retrieve(session, workspace_id, query, deps, doc_type=, industry=, k=, min_score=)` and `POST
/knowledge/search` `{query, doc_type?, industry?, k?, min_score?}`. Retrieval never generates text.

- Embeds the question (`kind="query"`), searches the knowledge collection in the workspace with `approved: true`,
  `doc_type` (one or a list) and, when `industry` is given, that industry or none (generic documents).
- Every hit is checked against Postgres: the document exists in the workspace, is approved, and the hit's `version` is
  the indexed version. A stale payload (for example text replaced but not yet reindexed) is never returned.
- Returns up to `k` (`KNOWLEDGE_DEFAULT_K`, 5; at most 50) chunks scoring at least `min_score`
  (`KNOWLEDGE_MIN_SCORE`, 0.3), each with chunk and document ids, title, type, industry, heading, position, text, score
  and a citation ("Title > Heading path").
- **No-answer signal**: `answerable` is false when no chunk passes, with `reason` `no_knowledge` (nothing approved and
  indexed matches the filters) or `below_threshold` (with `best_score` and up to three `near_misses` for the test box).
  Callers must say they do not know instead of guessing.
- Errors: 422 `invalid_query` (empty, longer than 2,000 characters, bad `k`, unknown type or industry), 400 when the
  providers are not configured, 503 when the embedding API or store fails.
- Tests in `tests/db/test_knowledge.py`: a known FAQ question returns the right chunk first, an off-topic question is
  not answerable, the threshold is tunable, filters by type and industry, and the **cross-tenant leak test**: the same
  question in another workspace returns nothing (not even near misses), on the memory store and a real Qdrant.

## Knowledge UI (5D)

Agent Management (`/agents`) links to **Knowledge** (`/agents/knowledge`,
`frontend/src/features/knowledge/KnowledgeManager.tsx`, client `knowledge-client.ts`, proxy
`/api/knowledge/[...path]`):

- the embedding provider, model, store and threshold in use, or why the knowledge base is unavailable;
- an upload form (file, optional title, type, industry);
- the documents with type, industry, indexing status ("Waiting to be indexed", "Indexing...", "Indexed · N chunks",
  "Indexing failed" with the reason; polled every 1.5 s while any document is being indexed), "Searchable", "Approved"
  or "Not approved", "Needs reindex", version, source and dates, and Approve or Unapprove, Reindex and Delete (with a
  confirmation step);
- a test box (question, optional type and industry) showing whether the question is answerable, the chunks with
  citation and score, and the closest matches under the threshold.

## Industry packs and company knowledge (5E)

**Industry packs** are YAML files, one folder per industry: `knowledge/packs/<industry>/pack.yaml`, where `<industry>`
is a taxonomy id (4E) or `generic`. Shipped: `education`, `media_creator` (YouTube and other creators) and `generic`
(the fallback, required). A new industry needs only a new folder; no code names an industry.

```yaml
version: 1
industry: education               # must equal the folder name; a taxonomy id or "generic"
name: Education
summary: ...
sub_industries: [k12_school]      # optional, must be under the industry in the taxonomy
departments: [{id, name, description}]
workflows: [{id, name, description, departments: [department ids], steps: [...]}]
pain_points: [{id, statement, workflows: [workflow ids], signals: [...], questions: [...]}]  # hypotheses
terminology: [{term, meaning}]
```

`app/services/industry_packs.py` loads and validates them: unknown keys, wrong version, empty sections, malformed or
duplicate ids, references to unknown departments or workflows, a folder that does not match, an industry or
sub-industry not in the taxonomy, a missing generic pack, or bad YAML raise `PackError` naming the file.
`pack_for(industry)` returns the industry's pack or the generic one. API (authenticated, the same for every workspace):
`GET /industry-packs` (summaries) and `GET /industry-packs/{industry}` (404 unless `fallback=true`, which returns the
generic pack with `fallback: true`). Every response has `kind: "hypotheses"` and a note, and every pain point
`status: "hypothesis"`: packs describe an industry, never one organization. Agents that use packs (Phase 6) must keep
that label.

**Company knowledge** is `knowledge/company/*.md`: templates for company profile, services, pricing policy, security
and privacy, FAQ, Institute OS capabilities and case studies, with front matter (`title`, `doc_type`) and `TODO:`
markers for the owner. `make knowledge-import [approve=1] [w=<workspace-id>]` (`scripts/import_company_knowledge.py`,
`services/company_knowledge.py`) imports them through 5B: files still containing `TODO` are skipped, each file is one
document per workspace keyed by `source_path`, re-importing updates changed files in place (new version, approval
cleared) and leaves unchanged ones alone, and indexing runs in the command itself. Setup and the manual check are in
`docs/KNOWLEDGE_SETUP.md`.

Tests: `tests/test_industry_packs.py` (shipped packs load, fallback, a new folder is enough, thirteen malformed cases)
and `tests/db/test_knowledge.py` (company import: TODO skipping, idempotency, update and re-approval, templates parse;
packs API labels hypotheses).

## AI Software Solution Builder (6A-6P)

Seven stages turn a researched organization into a proposal. Each stage is its own job and can be run, reviewed and
re-run independently; each needs the one before:

```
workflows -> inefficiencies -> opportunities -> blueprint -> automation -> impact -> proposal
```

**Layout.** Agents (`app/agents/builder/*.py`, prompts `app/prompts/<agent>/v1.md`) are pure functions of a
`BuilderContext` (organization, profile, usable research claims, industry pack) plus the earlier stages' artifacts;
they never touch the database. `app/services/builder.py` loads inputs, runs one stage (`execute_stage`) and stores its
artifacts; `app/services/builder_review.py` holds the owner's decisions and the per-stage overview;
`app/jobs/builder_stage.py` is the job (`builder_stage`, `max_tries=1`). Model stages are tracked agent executions
(3D) on the organization; the impact stage is arithmetic only.

**Tables (6A, migration `b6a921bd6c25`).** `builder_runs` (one row per stage run: stage, job, execution, status,
summary, error, the version produced), `organization_workflows`, `workflow_inefficiencies`, `software_opportunities`,
`software_blueprints`, `automation_workflows`, `impact_estimates`, `solution_proposals` and the append-only
`guardrail_overrides`. All are workspace-scoped and point at the organization (merge handlers move them on a merge).
Nothing is overwritten:

* Workflows and opportunities are *lineages*: an edit inserts version + 1 with the same `lineage_id` and marks the
  old row `is_current=false`. Review decisions (confirm, reject, accept) change the current row's status and record
  who, when and a note.
* The other artifacts are *generations*: a re-run writes rows with the next `version` and marks the previous set
  `is_current=false` (blueprints, automation and estimates also get `status=superseded`).

**Certainty.** The agent only ever stores `hypothesized` workflows; `basis` is `sourced` when a cited claim is sourced
or confirmed, else `hypothesis`. Only the owner confirms (with a required note saying how) or rejects. Rejected
workflows never reach later stages; only accepted opportunities reach the blueprint. Every figure an agent writes is a
labelled assumption (low, base, high, unit, basis); `label_numbers` turns any unlabelled number in free text into an
explicit "unsourced figure" assumption. Findings on confirmed workflows rank above those on hypothesized ones.

**Re-runs.** Workflows: confirmed, rejected and owner-added workflows are kept; a new hypothesis with the name of a
reviewed one is skipped, one with the name of a superseded hypothesis continues its lineage. Opportunities: one with
the title of a current one continues its lineage and keeps its accept or reject decision. Impact: owner-confirmed
inputs are kept for automations that still exist. A failed stage records why on its run, rolls back its partial
writes and leaves earlier artifacts untouched.

**Opportunities (6E, 6F).** The generator retrieves what the company can build from approved `capabilities` and
`services` knowledge (5C, `BUILDER_CAPABILITY_K` chunks per inefficiency); an opportunity citing no capability is
dropped, and without any capability knowledge the stage fails with a message saying what to fill in. Scoring is
deterministic (`services/opportunity_scoring.py`): components impact (linked inefficiency categories, confirmed
workflows weigh more), ease (1 - effort), confidence (share of grounded findings) and fit (best capability match),
combined with weights `BUILDER_WEIGHT_IMPACT`, `_EFFORT`, `_CONFIDENCE`, `_FIT` (any scale; normalized). Components
and a plain-language rationale are stored. A manual order (`PUT .../opportunities/order`) overrides the score order.

**Blueprint (6G)** follows `schemas.builder.Blueprint`: modules, key screens, data entities, user roles, integrations
(may be empty), automation triggers, delivery phases, risks, out of scope. Post-checks drop references to opportunities
that were not accepted and anything tied to a dropped module; a blueprint that loses a required section fails.
**Automation (6H)**: every proposed step maps to current step keys or is marked `new`, and a human checkpoint is added
when the model gave none. **Impact (6I)**: formulas in `docs/ESTIMATION.md`.

**Guardrail linter (6J)**, `services/guardrails.py`, never rewrites text; it returns violations with rule, message,
section and character span. Rules:

| Rule | Flags |
| --- | --- |
| `guaranteed_outcome` | "guaranteed", "risk-free", "100% accurate", "will definitely save", "promise" |
| `employee_replacement` | software replacing, removing or cutting staff, "no longer need the clerk" |
| `unlabelled_figure` | a percentage or multiplier in a sentence not marked as an estimate or assumption |
| `unverified_fact` | an unconfirmed workflow named without hedging ("to be confirmed", "we understand", "may") or a suggestion ("we suggest", "would"); the proposed-workflow section is skipped, and questions are never flagged. With `LintContext.about` set (outreach, 8E) only sentences about the reader ("you", "your", their name) count |
| `pressure_language` | "act now", "limited time", "last chance", "urgent" |
| `missing_section` | a required proposal section absent or empty |
| `unsupported_claim` | the model judge (`guardrail_judge` v1, `GUARDRAIL_LLM_JUDGE`): kept only when its excerpt is literally in the text |

An owner may keep a flagged passage with a reason of at least 10 characters (`guardrail_overrides`, append-only); an
override applies to the same rule, section and excerpt in later versions of the organization's proposals.

**Proposal (6K, 6O).** The model writes only the narrative (title, summary, intros, qualitative benefits, requirements,
next steps, one-page text); workflow steps, hours as a range, assumptions and the "to be confirmed" wording are added
from stored data (`compose`), in English or Hindi. The proposal stage always lints (rules and judge) and stores the
result. Status: `draft -> approved -> sent`, `approved -> draft`, any -> `archived`, `archived -> draft`; only drafts
are edited (an edit is a new version, linted again with the rules); approval is refused while a violation is not
overridden. **Export (6L)**: `GET /proposals/{id}/export?format=html|pdf` renders `app/templates/proposal.html` with
the bundled Noto Sans and Noto Sans Devanagari fonts (SIL OFL, embedded as data URLs) and the company name and contact
from the approved `company_profile` knowledge ("Company name: ..." line); PDF is printed by headless Chromium
(`PDF_CHROMIUM_PATH`, or Chrome/Chromium on PATH, in /Applications or in the Playwright cache). The owner-only price
band is never part of a proposal or an export.

**API.** `GET/POST /organizations/{id}/builder[/{stage}]` (overview with status, readiness, blocked reason and
staleness per stage; start a stage, 409 when blocked or another stage is running), `/builder/runs`,
`/builder/inefficiencies`, `/builder/opportunities` (+ `PATCH /{id}`, `PUT /order`, `POST /rescore`),
`/builder/blueprint[?version=]`, `/builder/blueprints`, `/builder/automation`, `/builder/impact`
(+ `PUT /impact/overrides`), `/builder/proposals`; `/organizations/{id}/workflows` (list, add, `PATCH` review or edit,
`/history`); `/proposals/{id}` (`PATCH`, `POST /overrides`, `POST /status`, `GET /export`). A stage is *stale* when an
earlier stage succeeded, or its items were reviewed or edited, after it last succeeded.

**UI (6N, 6O).** `features/builder/BuilderPanel.tsx` (stepper, run and re-run with polling, per-stage review) is the
organization's Solutions tab and the AI Software Builder page (`/builder?org=<id>`); `features/proposals/
ProposalView.tsx` shows lint findings highlighted in place, keeps a passage with a reason, edits drafts, changes status
and downloads PDF or HTML.

**Evaluation (6P).** `evals/suites/builder_cases.py` runs the agent chain on the three sample organizations and a
cross-industry case, scored on specificity, groundedness, banned claims and differentiation (`make eval s=builder`);
results and weak areas in `docs/EVAL_NOTES.md`.

Tests: `tests/test_builder_units.py` (post-checks, guardrail rules, estimator, scoring, blueprint schema) and
`tests/db/test_builder_pipeline.py` (every stage through the API and the job with scripted model replies,
prerequisites, reviews, versioning, staleness, approval and overrides, export, tenant isolation).

## Leads and CRM (7A-7C)

**Stages.** The product README that listed the eleven lead stages is not in the repository (REPO_AUDIT.md), and the
roadmap names only some of them; `app/services/lead_stages.py` is now the source of truth:

| Stage | Meaning | Can move to (plus Rejected and Do not contact from every open stage) |
| --- | --- | --- |
| Discovered | found or added, not researched | Researched, Contacted |
| Researched | research succeeded | Solution prepared, Contacted |
| Solution prepared | a proposal was approved (6O) | Researched, Contacted |
| Contacted | first outreach sent | Replied, Interested, Human intervention required, Demo scheduled |
| Replied | they answered | Contacted, Interested, Human intervention required, Demo scheduled |
| Interested | they want to talk | Human intervention required, Demo scheduled, Converted |
| Human intervention required | the owner must step in (12A) | Contacted, Interested, Demo scheduled, Converted |
| Demo scheduled | a demo is booked (12G) | Interested, Human intervention required, Converted |
| Converted | became a client; final here (18A) | none |
| Rejected | not a fit or declined; needs a reason | Discovered, Researched |
| Do not contact | opted out; needs a reason | Discovered, with a reason |

A reason (5+ characters) is required to enter Rejected or Do not contact and to leave Do not contact (the send policy,
8G, still checks suppression). `GET /leads/stages` serves this matrix to the UI.

**Tables (7A, migration `2433544dd529`).** `leads` (organization, stage, owner, source, stage reason,
`stage_changed_at`, `archived_at`) with a partial unique index: one lead per organization where `archived_at` is
null. `lead_activities` is the append-only timeline (created, stage_changed, owner_changed, note, merged, archived,
restored) with from/to stage, reason, actor (`user` or `system`) and data; its `created_at` comes from the
application clock so several entries written in one transaction keep their order.

**Automatic moves (7B)**, `services/leads.py`, subscribed to domain events in the API app and the worker:
`organization.created` creates the lead at Discovered (owner: the workspace's only member); `research.completed`
with status succeeded moves Discovered to Researched; `proposal.approved` (published by `POST /proposals/{id}/status`)
moves Discovered or Researched to Solution prepared, through Researched. A hook creates a missing lead first and never
moves a lead that is past or off its path. Hooks run after the publisher's commit in their own session; a failure is
logged and never breaks the publisher. `make leads-backfill [w=<workspace>]` gives existing organizations a lead
(Researched when they have a succeeded research run) and is safe to re-run.

**Merges.** Leads move to the winner with their timelines; when both organizations had an active lead the loser's is
archived (the winner's stays active). Revert moves it back and restores it.

**API.** `GET /leads` (filters: `stage` repeatable, `owner_id`, `unassigned`, `q` on name and city,
`include_archived`; sort and paging; `counts` per stage for board columns), `POST /leads` (409 `lead_exists`),
`GET/PATCH /leads/{id}` (owner), `POST /leads/{id}/stage` (422 `illegal_transition` naming the allowed stages, 422
`reason_required`), `POST /leads/{id}/notes`, `GET /leads/{id}/activities` (newest first), `GET /leads/stages`,
`GET /leads/owners`, `GET /organizations/{id}/lead`.

**UI (7C).** `/leads` (`features/leads/LeadsPage.tsx`): board and table views (`?view=table`), search, owner filter
(including unassigned) and stage filter with counts; cards drag between columns, the server decides and a refused move
shows its message; Rejected and Do not contact ask for a reason first; the drawer (`?lead=<id>`) and the
organization's Lead tab share `LeadDetail` (stage, owner, move to an allowed stage, note, timeline).

Tests: `tests/test_lead_stages.py` (matrix) and `tests/db/test_leads.py` (automatic lead, hooks, illegal moves,
reasons, timeline, owners, filters, merge and revert, backfill, tenant isolation).

## Outreach foundation (8A-8G)

Migration `5b7d57cb200e` adds `suppression_records`, `communication_channels`,
`conversation_sessions`, `communication_logs`, `campaigns`, `campaign_targets`, `message_drafts`
and `send_decisions`, plus consent fields on `organization_contacts`. Every new table that points
at an organization has a merge handler (rows follow the winner; a campaign target stays on the
merged organization, which is never contacted, when the winner is already in that campaign).

### Consent (8A)

`services/consent.py` `can_contact(session, org, contact, channel)` is the only consent gate:
campaign eligibility (8C) and the send policy (8G) call it and nothing else decides. It returns
every blocking reason:

1. The organization is merged, or its lead is at Do not contact.
2. An active suppression on the organization (any channel or this one) blocks every contact.
3. An active suppression on the contact's email address, email domain or phone (E.164), for this
   channel or `any`.
4. No address for the channel, or a known-invalid email.
5. Consent: `<channel>_opt_in = false` always blocks. Email also needs an opt-in, a
   `consent_basis` other than `unknown`, or a publicly listed business address (B2B legitimate
   interest). WhatsApp, SMS and voice need an explicit opt-in or a basis of `consent` or
   `existing_relationship`.

Identifiers are normalized before storing and matching (emails lowercased, phones to E.164 with
`DEFAULT_PHONE_REGION`), so `098765-43210` and `+91 98765 43210` are one value. Suppressions are
never deleted: `POST /suppressions/{id}/remove` needs the signed-in owner and a reason, sets
`removed_at`/`removed_by_id`, and logs a warning. API: `GET/POST /suppressions`,
`POST /suppressions/check`, `GET /suppressions/{id}`.

### Communications (8B)

`communication_channels` (kind, provider, sender identity, active or paused),
`conversation_sessions` (organization, contact, lead, status, `ai_paused` with reason, summary) and
`communication_logs` (direction, channel, provider, `provider_message_id` unique per channel kind,
status, subject, body, error, timestamps). `services/communications.record_message` is the only
writer; a duplicate provider id raises `DuplicateMessage`. `GET /organizations/{id}/communications`
is the timeline across channels in time order. `GET/POST/PATCH /channels` manage senders.

### Campaigns (8C, 8D)

A campaign has one channel, a language (`en`, `hi`), a daily cap, a send window (local hours) and
status `draft -> active <-> paused -> completed`, or `archived`. Targets come from organization
ids or from the organization filters (`q`, `state`, `city`, `industry`, `source`, `lead_stages`;
`POST /campaigns/{id}/targets/preview` counts first). Each organization is in a campaign once
(unique). The consent gate picks the best contact; a blocked organization becomes `skipped` with
the gate's reasons. `.../targets/recheck` runs the gate again. Target statuses: pending, drafted,
approved, sent, replied, declined, skipped.

UI: `/campaigns` (list with counts), `/campaigns/new` (details, target picker, review),
`/campaigns/{id}` (status controls, counts per status as filters, target picker, targets table with
skip reasons and draft status, write drafts, bulk approve, send approved). The draft drawer
(8F) shows the message, character count against the channel limit, lint findings, facts used,
edit, approve, reject, send now, earlier versions and every send decision.

### Outreach message agent (8E)

`agents/outreach/first_touch.py`, prompt `outreach_first_touch` v1. The model writes an opening
(which may cite numbered facts), a value line and one question; greeting, sender identity and the
opt-out line are fixed text in English or Hindi. Only sourced or confirmed claims are offered as
facts; unconfirmed workflows are offered only as things to ask about. Post-checks drop unknown
fact numbers and extra questions and trim to `OUTREACH_EMAIL_MAX_CHARS` / `OUTREACH_SHORT_MAX_CHARS`
(else the draft fails). `services/outreach.lint_draft` runs the 6J rules (with `about` set to the
reader) plus `missing_opt_out` and `missing_sender`. Generation runs as the `outreach_drafts` job
(`POST /campaigns/{id}/drafts/generate`).

### Draft approval (8F)

`message_drafts` keep versions in a lineage (`is_current`). Status: draft, pending_approval,
approved, rejected, queued, sent. An edit (`PATCH /drafts/{id}`) inserts a new version at
`pending_approval`, even from approved, and lints it again. `POST /drafts/{id}/approve` records
`approved_by_id` and `approved_at` and is refused while lint findings remain;
`POST /drafts/approve` approves many and reports each; reject needs a reason. `REQUIRE_APPROVAL`
(default true) means only approved drafts can be queued.

### Send policy and dispatch (8G)

`services/send_policy.evaluate_send` runs every rule and returns each result; a message goes only
when all pass. Rules (settings): `approved` (`REQUIRE_APPROVAL`), `consent` (8A),
`first_touch_window` (no message to the organization on any channel in
`SEND_FIRST_TOUCH_WINDOW_DAYS`), `max_follow_ups` (`SEND_MAX_FOLLOW_UPS`), `not_declined`,
`campaign_active`, `campaign_daily_cap`, `daily_cap` (`SEND_DAILY_CAP`, per local day),
`quiet_hours` (`SEND_QUIET_START_HOUR` to `SEND_QUIET_END_HOUR` in `SEND_TIMEZONE`, and the
campaign window), `ai_not_paused`, `sender_health` (an active channel, plus checks registered with
`register_health_check`, for 9H).

`services/dispatch.dispatch_message` is the only path to a provider: it evaluates, stores a
`send_decisions` row for every allow and deny with each rule's outcome, records the outbound log,
and calls the channel's sender (`integrations/channels`). Without a registered sender (providers
arrive in Phases 9-10) the message stays `queued`; on provider failure the log is `failed` and the
draft returns to `approved`; on success the draft and target are `sent` and the lead moves to
Contacted (created first if missing). `tests/test_dispatch_only_path.py` searches `app/` and fails
if any other module imports the sender registry or a provider library. API:
`POST /drafts/{id}/queue`, `POST /campaigns/{id}/send` (oldest approval first, stops at a cap or
quiet hours), `GET /drafts/{id}/decisions`.


## Email channel (9A-9H)

Migration `3e9b54b9171a` adds `email_events` and `unmatched_emails`, `campaigns.pause_reason`
and `complaint_count`, and contact email-validation fields. New message statuses: `sending`,
`complained`, `cancelled`; new draft status `cancelled`. Provider choice: Amazon SES (setup in
`docs/EMAIL_SETUP.md`).

### Sending (9A, 9B)

`integrations/email`: the `EmailProvider` contract (`EmailMessage` with text, HTML and headers;
`EmailSendError(permanent=...)`), adapters `smtp` (Mailpit in development, any SMTP server) and
`ses` (SES v2 `SendEmail` with the raw MIME message, a per-process rate limiter at
`SES_MAX_SEND_RATE`), and a test-only `fake`. An email channel's `provider` picks the adapter.

`dispatch_message` (8G) renders an allowed email (`services/email_render.py`: footer with sender,
company and `EMAIL_FOOTER_ADDRESS`, unsubscribe link, `Message-ID`, `Reply-To`
`sender+<log id>@domain`, `In-Reply-To`/`References` from the conversation, `List-Unsubscribe` and
`List-Unsubscribe-Post`), stores it on the log and queues a `send_email` job keyed by the log id.
The job calls `dispatch.deliver_email`, which sends at most once: a sent or cancelled log is
skipped, a log left `sending` by an interrupted attempt is failed instead of resent, the address
is validated if it never was (9C), and consent and the allow-list are checked again just before
sending. A temporary provider error puts the log back to `queued` for the job's retry.

Outside production every recipient must match `ALLOWED_RECIPIENTS` (send policy rule
`allowed_recipient`). `tests/test_dispatch_only_path.py` now also fails if anything outside
dispatch and the provider packages reaches an email provider or imports `boto3`/`smtplib`.

### Address validation (9C)

`services/email_validation.py`: syntax (`email-validator`), a disposable-domain list, MX lookup
(`dnspython`, cached `EMAIL_MX_CACHE_TTL_SECONDS`), role mailbox flag. Runs on contact create and
update, `POST /organizations/{id}/contacts/{cid}/validate-email`, and in the send job. `invalid`
blocks sending through the consent gate; a DNS timeout leaves `unknown`.

### Unsubscribe (9D)

`services/unsubscribe.py`: HMAC-signed tokens (key derived from `JWT_SECRET`, no expiry).
`GET /u/{token}` shows a confirmation page (opening a link must not unsubscribe: mail scanners
open links); `POST /u/{token}` (the button and RFC 8058 one-click) suppresses the address on every
channel, moves the lead to Do not contact, cancels queued messages and open drafts, and declines
open campaign targets. No login; a changed token gets a 400 page.

### Bounces and complaints (9E)

`POST /webhooks/email/ses` takes SNS messages: the signature is verified against the AWS
certificate (`integrations/email/sns.py`, SignatureVersion 1 and 2, certificate URL must be an
AWS SNS host) and the topic must be in `SES_SNS_TOPIC_ARNS`, else 403. SES notifications become
provider-neutral `DeliveryEvent`s applied by `services/email_events.py`, each stored once in
`email_events` (unique per provider event and address). Hard bounce: log `bounced`, email
suppression, contacts invalid. Soft bounce: counted; `EMAIL_SOFT_BOUNCE_LIMIT` suppress.
Complaint: log `complained`, suppression on every channel, campaign `complaint_count`. Delivery:
`delivered` unless already bounced or complained.

### Authentication check (9F)

`services/dns_check.py` reads SPF (on the MAIL FROM domain when given), the SES Easy DKIM CNAMEs
(`SES_DKIM_TOKENS`), DMARC and the MAIL FROM MX. `GET /settings/email-auth[?domain=&mail_from=]`
reports each record as ok, missing, invalid or unknown; the default domain is the active email
channel's.

### Inbound email (9G)

`services/inbound_email.py` parses a raw message, cuts quoted history, flags automatic replies
(`Auto-Submitted`, `X-Autoreply`, `Precedence`, out-of-office subjects) and matches it by
`In-Reply-To`/`References`, then the plus-address tag, then (for mail to one of our channel
addresses) a contact with the sender's address. Matched mail is an inbound log in the same
conversation (Message-ID as provider id, so re-ingesting is a no-op); a human reply marks the
campaign target `replied`; `message.received` is published after commit. Mail to our addresses
that matches nothing goes to `unmatched_emails` (`GET /communications/unmatched`). Sources: SES
receipt notifications on the same webhook, and Mailpit in development (`jobs/ingest_email.py`,
`make mail-ingest`, `POST /communications/ingest`).

### Deliverability (9H)

`services/deliverability.py` counts sent, delivered, bounced and complained email per sending
domain per local day. Over `DELIVERABILITY_WINDOW_DAYS`, once `DELIVERABILITY_MIN_SAMPLE` emails
went out, a bounce rate above `DELIVERABILITY_BOUNCE_RATE_MAX` or a complaint rate above
`DELIVERABILITY_COMPLAINT_RATE_MAX` makes the domain unhealthy; after each hard bounce or
complaint `enforce` pauses the workspace's active email campaigns with `pause_reason` (shown on
the campaign page, cleared on resume). Warm-up: day N of sending from a domain allows
`EMAIL_WARMUP_CAPS[N-1]` emails. Both feed the send policy's `sender_health` rule through
`register_health_check` (whose checks now receive the evaluation time). `GET /deliverability`
returns the numbers, the verdict and the paused campaigns.

## WhatsApp channel (10A-10D)

Migration `54c3cd3e02c0` adds `whatsapp_templates`, `unmatched_whatsapp` and `assisted_tasks`,
`conversation_sessions.last_inbound_at` (backfilled from inbound logs), and
`message_drafts.whatsapp_template_id` / `template_params`. Setup: `docs/WHATSAPP_SETUP.md`.

### Provider and webhook (10A)

`integrations/whatsapp`: the contract has two faces. `WhatsAppSender` (send a template or a text;
only dispatch may get one, `get_whatsapp_sender`, enforced by `tests/test_dispatch_only_path.py`)
and `WhatsAppTemplateManager` (list and submit templates; anyone, since it messages no one).
`meta_cloud` implements both against the Graph API (429, 5xx and Meta's throttling codes are
temporary; the rest permanent), verifies `X-Hub-Signature-256` and parses webhooks into neutral
`InboundMessage`, `StatusUpdate` and `TemplateStatus` events. `fake` is for tests.

`/webhooks/whatsapp`: `GET` answers Meta's verification when `hub.verify_token` matches
`WHATSAPP_VERIFY_TOKEN`; `POST` needs a valid signature with `WHATSAPP_APP_SECRET` (else 403, and
403 for everything when no secret is set), then applies template statuses, delivery statuses and
inbound messages, each idempotent.

### Templates (10B)

`services/whatsapp_templates.py` keeps the workspace's templates per channel: `submit` (name,
category, body with `{{1}}..{{n}}` and one variable source and example per placeholder), `sync`
(job `sync_whatsapp_templates`; templates gone from the provider become `missing`), and
`apply_status` for webhooks. `attach` maps a draft to a template, filling each value from its
source (`VARIABLE_SOURCES`) or the owner's value, one line each; it returns the preview and any
problem, and sends an approved draft back to pending approval. Editing a draft keeps its template
and recomputes the values (`refill`). Each template has a `cost_note` (Meta charges per delivered
template message by category and country). API: `/whatsapp/templates`, `/whatsapp/variables`,
`POST /drafts/{id}/whatsapp-template`.

### Sending with permission gating (10C)

Send policy: `allowed_recipient` now covers WhatsApp (+E.164 entries in `ALLOWED_RECIPIENTS`), and
the new `whatsapp_template` rule passes inside the contact's service window
(`last_inbound_at` within `WHATSAPP_SERVICE_WINDOW_HOURS`), else only for an approved template
with every value filled. The consent rule (8A) already requires a WhatsApp opt-in or a strong
consent basis.

Dispatch queues an allowed WhatsApp message as a `send_whatsapp` job (text inside the window, the
template otherwise; the log body is what the person receives) and `deliver_whatsapp` sends it at
most once with the same claim and re-check steps as email (`_claim`, `_recheck`). When the only
failing rules are the missing opt-in plus rules about automated sending (template, window, quiet
hours, caps, no channel, dev allow-list), dispatch creates an `assisted_tasks` row instead
(outcome `task`): the draft text and a `https://wa.me/<number>?text=...` link. `POST
/tasks/{id}/done` records the message as sent with provider `manual` (draft and target sent, lead
Contacted); `dismiss` returns the draft to approved. Opt-outs, suppressions, Do not contact,
declines and the first-touch window still deny. An unsubscribe (9D) dismisses open tasks.

Delivery statuses (`services/whatsapp_inbound.py`, `apply_status`) move a message to sent,
delivered and read, never backward; `failed` keeps Meta's error.

### Inbound and stop requests (10D)

`whatsapp_inbound.ingest` finds the channel by Meta's phone number id, the contact by E.164 number
(the one last messaged on WhatsApp first) and the message answered (WhatsApp's reply context, else
our latest message to them). It records an inbound log (the `wamid` keeps it unique), which sets
`last_inbound_at` and so opens the service window; media keep only their type and caption. Stop
requests (`is_stop_request`: whole-message phrases and, in messages of six words or fewer, stop
phrases in English, Hindi and Hinglish, plus opt-out buttons) suppress the number on WhatsApp
(source `reply`), set `whatsapp_opt_in = false`, cancel queued WhatsApp messages and drafts,
dismiss open WhatsApp tasks and decline the campaign target. Other human replies mark the target
`replied`; `message.received` is published after commit. Unknown numbers go to
`unmatched_whatsapp` (`GET /whatsapp/unmatched`); a stop request from one still suppresses it.

## Conversation intelligence (11A-11G)

Migration `6bf6af191cdf` adds `message_classifications`, the conversation's `needs_attention`, `attention_reason`,
`memory`, `summarized_messages` and `summarized_at`, and reply fields on `message_drafts` (`session_id`,
`reply_to_log_id`, `origin`: `ai` or `human`). Settings: `CONVERSATION_*`.

### Pipeline

`message.received` (published after commit by the email and WhatsApp ingesters, by the unmatched-queue assignment and by
the development simulator) is handled by `identity_resolution.on_message_received`, which queues a `process_inbound`
job. The job runs `services/conversation_pipeline.process_inbound` for the message: lead link and Contacted to
Replied, classification, objection memory, decline handler, escalation hooks (12A), rolling summary, reply draft or
handover. Every step's outcome is stored in the classification's `actions`; the classification row is unique per
message, so a repeated job does nothing. Without an LLM provider the rules still run and anything they cannot settle
is flagged for a person.

### Identity and threading (11A)

`services/identity_resolution.find_contact` maps an email address (lower case) or phone number (E.164) to a contact of
a live organization in the workspace, preferring the contact last written to on that channel; both ingesters use it. A
conversation is per organization and contact, not per channel, so email and WhatsApp from one contact share one
timeline (`GET /conversations/{id}`). Unknown senders wait in `unmatched_emails` / `unmatched_whatsapp` until the owner
assigns them (`POST /communications/unmatched/{kind}/{id}/assign`), which records the message in that contact's
conversation and runs the pipeline.

### Classification (11B)

`agents/conversation/classify.py`, prompt `conversation_classify` v1. Twelve labels (`models/conversation.Label`) plus
an objection type (`Objection`). Rules first: automatic replies flagged at ingest (`auto_reply`, `out_of_office`), a
WhatsApp stop keyword or a short "unsubscribe" (`opt_out`). Post-checks: evidence must be copied from the message (else
confidence is capped at 0.5); below `CONVERSATION_CLASSIFY_MIN_CONFIDENCE` the row is `needs_review` and, unless the
label is opt-out, not interested or complaint, the label becomes `question`. The owner can correct a label
(`PATCH /classifications/{id}`); a corrected opt-out or decline runs the decline handler. Eval: docs/EVAL_NOTES.md.

### Declines (11C)

`services/decline_handler.handle`: confident `opt_out` suppresses the contact's email and phone on every channel
(source `reply`), clears opt-ins, moves the lead to Do not contact and withdraws everything waiting (queued messages,
open drafts, targets, tasks); a WhatsApp stop keyword stays WhatsApp-only (10D). Confident `not_interested` withdraws
the same things and moves the lead to Rejected without suppressing anyone. A low-confidence stop label or a complaint
pauses the conversation and flags a person. Each path is logged and stored.

### Memory and context (11D)

`services/conversation_memory.py`. Every `CONVERSATION_SUMMARY_EVERY` new messages the summary agent (prompt
`conversation_summary` v1) rewrites the summary from the previous one plus the new messages and adds requirements,
objections and preferences, each tied to the inbound message that states it; the merge never drops an item.
`build_context` assembles organization, approved proposal one-pager, summary, memory, the last
`CONVERSATION_CONTEXT_MESSAGES` messages and retrieved knowledge, then trims to `CONVERSATION_CONTEXT_TOKENS` (weakest
knowledge first, then older messages, then the proposal), estimating tokens conservatively.

### Replies (11E, 11F)

`services/replies.draft_reply`: no reply for opt-outs, declines, automatic replies and wrong contacts, nor while the
conversation is paused. Objections: the first gets the owner's approved answer from the objection library
(`knowledge/company/objections.md`, doc type `objections`, `services/objections.py`) as written; later ones only a fixed
message asking permission to follow up or close. Pricing, demo requests, custom development and complaints raise a
handover flag. Anything else goes to the reply agent (`agents/conversation/respond.py`, prompt `conversation_reply`
v1) with numbered sources (approved proposal, approved knowledge chunks); it must cite one or hand over. Greeting,
signature and the AI disclosure (when the person asks whether they are talking to a bot) are fixed text. Drafts are
`kind=reply`, `origin=ai`, linted without the outreach-only rules, `pending_approval`, and supersede the
conversation's earlier waiting AI reply. `CONVERSATION_AUTONOMY` only allows `draft_only`.

Handover flags go through `services/conversations.flag_attention`, which marks the conversation and opens or
refreshes the intervention for that reason (12B). The send policy's `ai_not_paused` rule now stops only
`origin=ai` drafts, so the owner's own replies (`POST /conversations/{id}/reply`, sent through dispatch) still go.

### Inbox (11G)

`api/conversations.py`: `GET /conversations` (filters: channel, status, attention, paused, drafts waiting,
organization, search), conversation detail with messages, labels, memory and drafts, pause and resume, clear
attention, owner reply, label correction, and `POST /communications/simulate` (not in production) to try the pipeline
without a provider. Frontend: `/communications` (`features/communications`: inbox, conversation view reusing the 8F
draft panel for edit, approve and send) and the organization's Communications tab.

## Human intervention (12A-12G)

### Qualification (12A)

After classification and the decline handler, the pipeline runs `services/qualification.after_classification`
(registered by `conversation_pipeline` itself). Rules first (`services/escalation_rules.py`): the label maps to a
trigger (interested → `interest`, demo request, pricing request → `pricing`, custom development, complaint), and
phrases add `meeting_request` (in person, English and Hindi) and `pricing` (discounts, negotiation). A classification
marked for review escalates as `needs_review`; declines and automatic replies never escalate; an unclassified message
is already flagged once as `unclassified`. Only when no rule fired does the lead qualification agent
(`agents/conversation/qualify.py`, prompt `conversation_qualify` v1) look; it is told to escalate when in doubt, and
a failure escalates as `needs_review`. The decision is stored in `message_classifications.qualification`. Interest
moves the lead to Interested (from Contacted or Replied); any other trigger to Human intervention required (from
Contacted, Replied or Interested). A label corrected by the owner to an escalating label runs the rules again.

### Interventions and notifications (12B)

`human_interventions`: one active row per conversation and reason (partial unique index on `(session_id, reason)`
while open, acknowledged or in progress). The same trigger again adds the message to `data.log_ids`, counts it
(`trigger_count`) and can raise the urgency, but does not notify again; the same message raising it twice (rules and
the reply agent's handover) counts once. Lifecycle (`services/interventions.py`, `api/interventions.py`): acknowledge,
take over (status `in_progress`, the conversation's AI is paused, so the send policy stops AI drafts while the
owner's replies go), resolve with an outcome, optional lead stage and optional resume, or dismiss. Closing the last
active intervention clears the conversation's attention flag.

`notifications`: one row per workspace member and event, shown from `deliver_after`. `notification_preferences`:
one row per user (defaults when missing). Interventions, handover packets, notifications and demos follow
organization merges (`MoveRowsMergeHandler`).

### Handover packets (12C)

`services/handover.py` assembles, from stored facts, the organization, up to five contacts, the lead stage, the
trigger and its message, the conversation summary, requirements, objections and preferences (11D), the approved
proposal's one page (6K), research claims still inferred, assumed or unverified (claims to confirm), the last eight
messages and the transcript link (`/communications?c=<conversation>`). The handover agent
(`agents/conversation/handover.py`, prompt `conversation_handover` v1) writes only `summary` and `next_action` from
those facts; without a model or on failure the conversation summary and the trigger's recommended action stand in.
Each build is a new `handover_packets` version. The pipeline builds them once at its end (after the summary update)
for every active intervention of the conversation, so a new message regenerates the packet; a build with nothing new
is skipped. `POST /interventions/{id}/packet` forces one.

### Realtime (12D)

`services/realtime.py`: events go through Redis pub/sub on `rt:ws:<workspace>` (`job.updated` from the job runner,
`agent_execution.updated` from execution tracking, `message.received` from the event dispatcher) and `rt:user:<user>`
(`notification.created`). Payloads carry ids and a few fields, never message bodies. Publishing never raises.
Browsers cannot set headers on a WebSocket, so `POST /realtime/ticket` (signed in as usual) returns a ticket signed with
a key derived from, but different from, the JWT secret (so it is not an API token), valid for
`REALTIME_TICKET_SECONDS`. `WS /ws?ticket=` subscribes to the user's channel and the ticket's workspace only; a bad
ticket closes with 4401. Frontend: `src/lib/realtime.tsx` (`RealtimeProvider` in the dashboard providers) gets a
ticket through the Next proxy, reconnects with exponential backoff and jitter, pings every 25 s and invalidates the
react-query keys each event touches; `useLive()` is false while disconnected and pages poll (`pollWhenOffline`).

### Notification delivery (12E)

`services/notify.py`: `notify()` creates a row per member; inside the user's quiet hours (their time zone) anything
below high urgency is deferred to the end of quiet hours, in the app and by email. Email goes to the preference
address or the account email when email is on and the urgency reaches `email_min_urgency`. After the commit,
`flush_pending()` pushes due notifications and queues the `deliver_notifications` job; the worker's cron runs
`deliver()` every five minutes for deferred ones and sends several due together as one digest. Owner emails go
through `dispatch.send_owner_email` (provider `NOTIFY_EMAIL_PROVIDER`, from `NOTIFY_FROM_ADDRESS`): they are not
outreach, so the send policy, suppression and the recipient allow-list do not apply, and dispatch stays the only
module that reaches a provider. Preferences: `GET/PUT /notification-preferences`, and a form under Settings.

### Intervention UI (12F)

`/intervention` (`features/intervention/InterventionPage.tsx`): the queue (most urgent first; resolved and
dismissed views), the selected item's handover packet (briefing, their message, organization, contacts,
requirements, objections, claims to confirm, proposal, latest messages, transcript link), acknowledge, take over,
schedule a demo, resolve with outcome and lead stage (only the stages the lead may move to), dismiss. The notification
bell in the app header shows the unread count and the latest items.

### Demos (12G)

`demos` (`services/demos.py`, `POST /organizations/{id}/demos`, `GET /demos`, `PATCH /demos/{id}`,
`GET /demos/{id}/ics`): scheduling moves the lead to Demo scheduled, resolves the intervention it came from (outcome
`demo_scheduled`) and sets a high-urgency reminder `DEMO_REMINDER_HOURS` before the demo (right away when sooner).
Rescheduling or cancelling replaces the pending reminder and bumps the ICS `SEQUENCE`. The ICS file (RFC 5545, one
VEVENT with a stable UID, UTC times, escaped text, lines folded at 75 octets, `METHOD:CANCEL` once cancelled) is for
the owner's calendar; nothing is sent to the organization. The form is in the lead drawer, the Lead tab and the
intervention view.

## Orchestration (13A-13F)

LangGraph graphs in `backend/app/graphs/` decide the order, branches and human gates of work the
services already do; they hold no business rules of their own. The pattern (`graphs/runtime.py`):

* **State is ids and statuses** (`graphs/state.py`), checkpointed after every node. Nodes load rows
  by id and call service functions only.
* **Run-time objects travel in the config**, never the state: `config_for(GraphContext(...),
  thread_id)` carries the database session, the providers (`GraphDeps`) and an observer.
* **One thread per run** (`pipeline:<run id>`). Checkpoints live in Postgres through
  `langgraph-checkpoint-postgres` (psycopg, the same database, LangGraph's own `checkpoint*`
  tables, created on first use and ignored by Alembic). A run resumes from its checkpoint after a
  worker restart.
* **Human gates are `interrupt()` calls**; `Command(resume=answer)` continues them and the gate node
  re-checks its condition (asking again with `gate_error` when it is not met).
* **`node(name, fn)` wraps every node**: the observer may stop the run before it (cancel, pause,
  budget) and records the outcome after it. A node that raises leaves no checkpoint, so invoking
  the thread again with no input runs that node again (retry) without repeating earlier nodes.
  Transient connection errors are retried in place (`RetryPolicy`); model and rule failures are
  recorded and retried by a person.

`graphs/demo.py` is the two-node proof (13A): its test interrupts, closes the checkpointer, opens a
new one and resumes.

### Research subgraph (13B)

`research → classify → validate → [research_review]`. `research` runs (or reuses) a research run
through `services.research.execute_research`; `classify` and `validate` re-run a post-extraction
step that failed on the run (`research.rerun_step`) without fetching again; `validate` decides
sufficiency (`PIPELINE_MIN_RESEARCH_CONFIDENCE`, `PIPELINE_MIN_BACKED_CLAIMS`, and a failed run is
always insufficient). Insufficient data stops at `research_review`: continue as it is, or retry.

### Builder subgraph (13C)

The seven stages in order, each a builder run executed by `services.builder.execute_stage`, with
gates after workflows (keep at least one; rejected ones are excluded downstream), opportunities
(accept at least one; the answer may carry accept and reject ids) and proposal (approved, with the
usual guardrail rules; the answer may approve). A failed stage fails the node; retry runs that
stage only.

### Conversation subgraph (13D)

`process_inbound` (queued by the `message.received` dispatcher hook) runs
`intake → route → [decline] → qualify → remember → [reply] → finish`. The branch table is in
`graphs/conversation.py`: suppress (opt_out), stop (not_interested), review (complaint, or an
opt-out or decline below the confidence threshold), escalate (interested, pricing, demo, custom
development), answer (question, other, unclassified), automatic (auto-reply, out of office, wrong
contact). Each classification's `actions` starts with a `route` entry naming the branch. This graph
has no checkpointer: one message is one job, and the classification row makes it idempotent.

### Pipeline runs and controls (13E)

`graphs/pipeline.py`: research subgraph → builder subgraph → (with a campaign) `outreach_draft` →
`draft_approval` gate → `send`. The send node only takes an approved, current draft (whatever
`REQUIRE_APPROVAL` says) and goes through `dispatch_message`, so the send policy (8G) decides; a
refusal fails the node with the policy's reason.

`pipeline_runs` (one row per run: status, control, current node, gate, options, ids-only state,
history, error, cost, job) and `services/pipeline.py` provide start, resume (answer a gate), pause,
cancel and retry, through `POST /organizations/{id}/pipeline` and `/pipeline/runs[/{id}[/resume|
/pause|/cancel|/retry]]`. Every invocation runs in a `pipeline_run` job (`max_tries=1`). Before each
node the observer applies a requested cancel or pause and checks the workspace's daily AI budget
(3D): the run becomes `cancelled`, `paused` or `budget_exceeded`. At most
`PIPELINE_MAX_CONCURRENT_RUNS` runs per workspace are queued or running, and an organization has one
unfinished run at a time. Cost per run is the LLM spend recorded for the organization since the run
was created. Restarts are idempotent: a job that runs again continues from the last checkpoint and
nodes skip work their run already finished. A run marked running whose job is gone can be retried
or cancelled.

### Monitor (13F)

`/agents/executions`: runs with status, current node and cost; a run's progress strip, gate panel
(continue, accept opportunities, approve, research again), pause, cancel and retry, history, and the
agent calls counted in its cost (errors with email addresses and phone numbers hidden). Pages update
from the `pipeline.updated` realtime event (published at every node and status change) and poll
while realtime is down. Organizations start a run from their Overview tab.

## MVP integration and release (14A-14G)

**Overview (14A).** `GET /overview` (`api/overview.py`) returns the workspace's MVP numbers, each
defined in the module docstring: organizations (not merged or archived), researched (profile has
`last_researched_at`), contacted (organizations with an outbound message that left: sent,
delivered, read, bounced or complained), messages sent, delivered, bounced and complained with
delivery, bounce and complaint rates over sent (null when nothing was sent), replies (inbound
messages) and organizations replied, interested (leads at Interested or beyond), demos (not
cancelled; upcoming), "needs you" counts (open interventions, drafts waiting for approval, pipeline
runs waiting at a gate), leads per stage, and sent and received messages per day for 14 days in
`SEND_TIMEZONE`. The Overview page shows cards, the funnel and the activity chart, with empty
states; `pipeline.updated` and `message.received` refresh it.

**Settings (14B).** `services/workspace_settings.py`, table `workspace_settings` (one row per
workspace):
- *Policy overrides*: `send_daily_cap`, `send_quiet_start_hour`, `send_quiet_end_hour`,
  `send_timezone`, `send_max_follow_ups`, `send_first_touch_window_days`. `GET/PUT
  /settings/policy` (null resets a value to the environment's). `evaluate_send` (8G) starts with
  `workspace_settings.effective()`, so an edit applies to the next draft checked. Approval stays
  required and autonomy stays `draft_only`.
- *Integrations*: `GET /settings/integrations` lists database, Redis, language model, web search,
  discovery, knowledge base, email and WhatsApp: configured or not, the provider, non-secret
  details (models, sender addresses, whether each key is set) and the last test. Secret values are
  never returned. `POST /settings/integrations/{key}/test` runs a cheap check (a query, a ping, one
  five-token model call, provider set-up only for paid search and discovery) and stores the
  result; error text is scrubbed of configured secret values. `POST /settings/test-email` sends
  the signed-in owner a test email (unique subject) through the notification provider (Mailpit in
  development).

**Agent management (14C).** `services/agent_config.py` lists the 13 roadmap agents (`AGENTS`):
their execution names, prompts, and whether they are built (Voice Conversation
is not; Client Success is, since 18G). Table `agent_configurations` (workspace, agent, `enabled`, `model_tier`,
`prompt_versions`, `temperature`, `autonomy`); `GET /agents` seeds the defaults for built agents
and adds 7-day runs, failures and cost; `PATCH /agents/{key}` validates (tiers fast or smart, only
existing prompt versions of that agent, autonomy `draft_only`). The job runner wraps every job in
`agent_config.active()`, which puts the workspace's configuration in a context variable
(`core/agent_overrides.py`) for that job:
- `track_execution` refuses a disabled agent before any model call (`AgentDisabled`, execution
  recorded as `blocked`); research, builder stages, drafts and discovery fail with "The <agent> is
  turned off in Agent Management. Turn it on to run it.";
- the tracked LLM client uses the configured tier and temperature instead of the call's own;
- `get_prompt` loads a pinned prompt version.
A change applies from the next job; a running job keeps what it started with.

**End-to-end tests (14D, 14E).** `backend/tests/e2e/test_mvp_flow.py` runs the MVP offline through
the API and the job runner: add an organization with a contact, a pipeline run that researches the
sample school site, builds and approves a proposal, adds the campaign target and drafts the first
message; the owner approves; the run sends (email job, fake provider); a reply with `In-Reply-To`
is ingested; the `process_inbound` job classifies it, moves the lead, opens an intervention with a
handover packet and notifies the owner in the app and by email. It asserts the lead activities, the
communication history, the campaign target and the overview; a second test shows that continuing
without approval sends nothing. CI runs it as its own step. `frontend/e2e/mvp.spec.ts`
(Playwright, `make e2e-ui`) is the pre-release browser check against a running stack
(docs/MVP_ACCEPTANCE.md, section 4).

**Security smoke (14F).**
- `tests/security/test_tenant_isolation.py` replays the MVP flow in workspace A, then calls every
  route with a path parameter, with every method, as workspace B with A's ids: none may succeed
  or return A's data, and A's records are unchanged afterwards. An unmapped path parameter fails
  the test.
- `core/limits.py`: `LoginLimiter` (failed sign-ins per email, `LOGIN_MAX_ATTEMPTS` in
  `LOGIN_WINDOW_SECONDS`, five times that per client address; 429 with `Retry-After`; in memory,
  per API process) and `BodySizeLimit` (413 above `MAX_REQUEST_BYTES`, declared or streamed).
- CORS allows only the app's origins, methods (GET, POST, PUT, PATCH, DELETE) and headers
  (Authorization, Content-Type, Accept, X-Workspace-Id).
- CI adds a gitleaks scan of the whole history (`.gitleaks.toml` allows only LLM cassette request
  hashes), `pip-audit` of the locked runtime dependencies and `npm audit --omit=dev
  --audit-level=high`. Next's bundled PostCSS is overridden to a patched version
  (`overrides` in `frontend/package.json`).

**Acceptance (14G).** `docs/MVP_ACCEPTANCE.md`: the eight criteria with their automated evidence,
the dry run and pilot checklists, and tables for cost per organization, rates and defects.


## Production hardening (15A-15I)

- **Roles (15A).** `core/permissions.py`: roles owner, admin, sales and viewer, and the
  `Permission` each route needs (`ROUTES`, one entry for every route, or `PUBLIC`).
  `Authorized` on each router checks the member's role; a route missing from the table fails
  `tests/test_permissions.py`. The role matrix in docs/SECURITY.md is generated from the table.
- **Audit (15B).** `services/audit.py` appends sensitive actions (approvals, overrides,
  suppression removals, exports, role changes, privacy requests) to a per-workspace hash chain
  in the same transaction as the action; `verify` recomputes it.
- **Privacy (15C).** `services/privacy.py`: export a contact, erase a contact (text replaced
  with `[erased]`, suppressions kept and added), and the nightly purge of declined organizations
  after `DECLINED_RETENTION_DAYS`. docs/PRIVACY_NOTICE.md.
- **Resilience (15D).** `core/circuit.py`: a circuit breaker per provider; registries return
  `Guarded(...)` clients so an outage fails fast with a clear error. Request ids and rate-limit
  headers reach the browser through the proxy.
- **Observability (15E).** `services/system_health.py` collects queue, failure, AI-spend, email
  and breaker numbers; `/metrics` exposes them to Prometheus; `services/alerts.py` raises bounce,
  budget and job-failure alerts every 15 minutes. docs/OBSERVABILITY.md.
- **Deployment, backups, load and runbook (15F-15I).** Containers and `infra/deploy` scripts
  (Cloud Run), nightly backups with a restore drill, a load smoke test, docs/RUNBOOK.md,
  docs/DEPLOYMENT.md, docs/COSTS.md and docs/PRODUCTION_CHECKLIST.md. The cloud steps are not
  run here (tracker: Blocked or Partial).

## Voice (16A-16F)

The decision record is docs/decisions/voice-provider.md (16A; needs the owner's sign-off).
`integrations/voice` is the provider contract with a fake; `models/call.py` stores each call with
its policy decision, transcript and outcome. `services/voice_policy.py` (16B) is the voice
counterpart of the send policy: voice switched on, consent, a recent DND scrub for promotional
calls, calling hours, a daily cap and disclosure. `agents/voice/conversation.py` (16C) drives a
scripted, grounded conversation; `dispatch.place_call` is the only way to place a call (16D needs a
real provider: Blocked). `services/call_ingest.py` and `/webhooks/voice/{provider}` (16E) turn the
provider's events into the call record, the transcript, the communication log and the
conversation pipeline. The Calls page and campaign voice scripts are 16F. docs/VOICE_SETUP.md.

## More channels (17A-17D)

All channels pass the same consent gate (8A), send policy (8G) and `dispatch` path.
- **SMS (17A).** `integrations/sms` (contract, registry behind a breaker, fake);
  `sms_templates` with DLT ids, and the send-policy rule `sms_template` lets only text that matches
  a registered template out. `/webhooks/sms/{provider}` handles stop keywords and delivery
  receipts. No real provider adapter yet (Partial).
- **Forms and LinkedIn (17B, 17C).** Never automated: the send policy's `human_sends` rule turns
  them into assisted tasks with the form page or profile link. `POST /communications/paste` records
  a reply pasted from LinkedIn into the conversation.
- **Messenger and Instagram (17D).** `integrations/social/meta.py` (Send API) and `/webhooks/meta`
  (signed). The `social_window` rule allows a reply only within 24 hours of their message;
  otherwise an assisted task. Unknown senders wait in `unmatched_inbound` until assigned.
docs/CHANNELS_SETUP.md.

## Clients, projects and support (18A-18H)

- **Conversion (18A).** `services/clients.py`: `convert` turns a lead at Interested, Human
  intervention or Demo scheduled into a `clients` row (one live client per organization, a partial
  unique index), links the contacts, records history and moves the lead to Converted. `revert`
  puts the lead back at the stage it came from; nothing is deleted.
- **Profile (18B).** `timeline` merges client history, lead activities, messages, proposals,
  demos, projects and tickets. The client page has timeline, projects, feedback, billing, support
  and summary tabs.
- **Feedback (18C).** `client_feedback` keeps client words (verifiable) apart from internal notes;
  `may_publish(scope)` needs explicit permission for that scope and none withdrawn. A case study
  is drafted only from verified, publishable feedback.
- **Projects (18D).** `services/projects.py`: `project_from_proposal` turns an accepted proposal's
  modules, integrations and triggers into requirements (with estimated days from the estimate) and
  its delivery phases into milestones; actual days are summed as work finishes.
- **Billing (18E).** Invoices and payments recorded by hand (no payment provider); overpayment is
  refused; overdue reminders go to owners and admins. Permissions `billing.view` and
  `billing.manage`.
- **Support (18F).** Tickets (resolution required to close) and service renewals with a reminder
  14 days ahead; the worker's `billing_and_renewal_reminders` cron runs both.
- **Client Success Agent (18G).** `services/client_memory.py` indexes a client's history in the
  knowledge store (collection purpose `client_memory`); `agents/client_success/summary.py`
  summarizes with citations, and a summary without a valid citation is refused.
- **Routing (18H).** The conversation graph sends a message from an active client to the `client`
  branch: a ticket, an acknowledgement draft for approval and an intervention of kind
  `client_message`, never sales replies. Campaigns skip clients, and the send policy's
  `not_a_client` rule blocks first touches and follow-ups to them.

## Analytics (19A-19E)

Definitions are in docs/ANALYTICS.md and the service docstrings.
- **Campaign analytics (19A).** `services/analytics.py` `campaigns`: the funnel (targets,
  contacted, replied, interested, converted) with rates, breakdowns by channel, campaign and
  template, and a daily series, filtered by period, channel and campaign. `GET
  /analytics/campaigns`. Index `ix_communication_logs_analytics` serves the period queries.
- **Costs (19B).** Table `cost_entries`; `services/costs.py` `sync` fills it idempotently from
  agent executions, discovery runs, sent messages and calls (rates in settings), plus manual
  entries; `summary` gives totals per currency and the cost per qualified prospect and per client.
  The worker syncs daily (`sync_cost_ledger`); the owner can sync from the page.
- **Quality (19C).** `analytics.quality`: classification accuracy from owner corrections,
  opportunity and proposal acceptance, actual against estimated days, and guardrail findings on
  drafts and proposals.
- **UI (19D).** The Analytics page: funnel tiles, a daily chart with a table view, breakdown
  tables, costs and quality; `GET /analytics/export?report=` returns each report as CSV.
- **Monitoring (19E).** `GET /settings/monitoring` (settings.manage) returns the workspace's
  system-health snapshot, the last day's failed jobs, provider breakers and AI spend against the
  budget; the Settings page shows it and refreshes every 30 seconds.
