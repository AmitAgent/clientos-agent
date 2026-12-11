# ClientOS AI — Implementation Tracker

Source of truth for progress. Details for every ID are in `docs/IMPLEMENTATION_ROADMAP.md`.

**Statuses:** `Pending`, `In Progress`, `Blocked`, `Partial`, `Done`, `Deferred`. Update the Status column only after the subphase completion criteria are all met. Splitting a subphase adds rows `<ID>.1`, `<ID>.2` and keeps the original row as the parent.

**Progress:** 31 of 136 subphases done (104 MVP, 32 post-MVP).

**Next subphase:** 6A (2I, 3A, 4B, 4C and 4E need their manual real-provider runs; 4G and 5D need a browser check; 5E needs the owner's company knowledge)

## Master checklist

| ID | Phase | Subphase | Objective | Dependencies | Complexity | Status |
|---|---|---|---|---|---|---|
| 1A | 1 Foundation | Repository audit and structure | Establish a verified baseline of what exists in the repo and fix the monorepo layout. | None | Small | Done |
| 1B | 1 Foundation | Local infrastructure (Docker Compose) | One-command local Postgres, Redis and a fake SMTP inbox, sized for 8GB RAM. | 1A | Small | Done |
| 1C | 1 Foundation | Backend skeleton (FastAPI) | A runnable, configurable FastAPI service with health endpoints. | 1A | Small | Done |
| 1D | 1 Foundation | Database layer and migrations | Async SQLAlchemy plus Alembic wired to Postgres with a reusable base model. | 1B, 1C | Small | Done |
| 1E | 1 Foundation | Frontend skeleton and app shell | Next.js dashboard shell containing all 13 navigation sections as placeholders. | 1A | Medium | Done    |
| 1F | 1 Foundation | Frontend-backend connectivity | Frontend talks to the backend through one typed API client. | 1C, 1E | Small | Done    |
| 1G | 1 Foundation | Authentication backend | Secure single-owner login with JWT sessions. | 1D | Medium | Done |
| 1H | 1 Foundation | Authentication frontend | Login flow and protected dashboard routes. | 1F, 1G | Small | Done    |
| 1I | 1 Foundation | Workspace tenancy foundation | Every business table is workspace-scoped from day one so multi-tenant isolation is not a retrofit. | 1G | Medium | Done |
| 1J | 1 Foundation | Background job runner | Reliable asynchronous jobs with visible status, used by research, imports, sends and agents. | 1B, 1D, 1I | Medium | Done |
| 1K | 1 Foundation | Test, lint and CI baseline | One command and one CI workflow that gate every later subphase. | 1D, 1E | Small | Done    |
| 2A | 2 Organization Management | Organization data models | Canonical organization and contact tables. | 1I | Small | Done    |
| 2B | 2 Organization Management | Organization and contact API | Workspace-scoped CRUD for organizations and contacts. | 2A | Medium | Done    |
| 2C | 2 Organization Management | Organizations list UI | Searchable, filterable organization table. | 1H, 2B | Medium | Done    |
| 2D | 2 Organization Management | Organization forms and profile shell | Create and edit organizations, and an organization profile page with tab placeholders. | 2C | Medium | Done    |
| 2E | 2 Organization Management | CSV import | Bulk-load organizations from a CSV with preview and error report. | 2B, 1J | Medium | Done    |
| 2F | 2 Organization Management | Duplicate detection | Surface likely duplicate organizations without ever merging automatically. | 2B | Medium | Done |
| 2G | 2 Organization Management | Duplicate merge workflow | Safe, auditable merge of two organizations. | 2F, 2D | Medium | Done |
| 2H | 2 Organization Management | Discovery provider interface | A provider-agnostic discovery contract with a fake provider for tests. | 2B, 1J | Small | Done |
| 2I | 2 Organization Management | Google Places discovery adapter | First real discovery source with strict cost control. | 2H | Medium | Partial |
| 2J | 2 Organization Management | Discovery job and UI | Run discovery from the dashboard and review what was found. | 2I, 2F, 2C | Medium | Done |
| 3A | 3 AI Platform Core | LLM provider abstraction | One interface for model providers with usage tracking. | 1C | Medium | Partial |
| 3B | 3 AI Platform Core | Structured output layer | Typed, validated LLM outputs with automatic repair. | 3A | Medium | Done |
| 3C | 3 AI Platform Core | Prompt registry | Versioned prompts stored as files. | 1C | Small | Done |
| 3D | 3 AI Platform Core | Agent execution logging and budgets | Every agent call is recorded and cost-capped. | 3A, 3C, 1I | Medium | Done |
| 3E | 3 AI Platform Core | Evidence and claim model | Make "fact versus assumption" a first-class data concept. | 3D, 2A | Medium | Done |
| 3F | 3 AI Platform Core | Agent test harness | Repeatable tests and evaluations for LLM behavior. | 3B | Medium | Done |
| 4A | 4 Organization Intelligence | Web fetch tool | Safe page fetching with extraction and caching. | 1D | Medium | Done |
| 4B | 4 Organization Intelligence | Search tool | Find an organization's own pages through a search API. | 1C, 2A | Small | Partial |
| 4C | 4 Organization Intelligence | Page claim extraction | Turn one page into sourced claims. | 3B, 3C, 3E, 4A | Medium | Partial |
| 4D | 4 Organization Intelligence | Research pipeline | Bounded multi-page research run for one organization. | 4C, 4B, 1J | Medium | Done |
| 4E | 4 Organization Intelligence | Industry classification and context summary | Classify the organization and write a short context summary that separates known from assumed. | 4D, 3E | Medium | Partial |
| 4F | 4 Organization Intelligence | Validation and uncertainty handling | Catch weak or contradictory research and put humans in the loop. | 4E, 3E | Medium | Done |
| 4G | 4 Organization Intelligence | Research UI | Review research in the organization profile. | 4F, 2D | Medium | Partial |
| 5A | 5 Knowledge Base and RAG | Vector store and embeddings abstraction | Qdrant behind an interface with tenant filtering. | 1B, 1I | Medium | Done |
| 5B | 5 Knowledge Base and RAG | Knowledge document ingestion | Upload, chunk and index company knowledge. | 5A, 1J | Medium | Done |
| 5C | 5 Knowledge Base and RAG | Retrieval API | Grounded retrieval with an explicit "no answer" signal. | 5B | Small | Done |
| 5D | 5 Knowledge Base and RAG | Knowledge UI | Manage and test knowledge from the dashboard. | 5C, 1E | Medium | Partial |
| 5E | 5 Knowledge Base and RAG | Industry packs and company knowledge seed | Data-driven industry knowledge and the owner's company knowledge as editable files. | 5B, 4E | Medium | Partial |
| 6A | 6 AI Software Solution Builder | Builder data models | Tables and schemas for every builder artifact, versioned. | 2A, 3E | Medium | Pending |
| 6B | 6 AI Software Solution Builder | Workflow Discovery Agent | Map departments and workflows from the organization profile and industry pack. | 6A, 4E, 5E, 3F | Medium | Pending |
| 6C | 6 AI Software Solution Builder | Workflow review API | Let the owner confirm, reject or add workflows. | 6B | Small | Pending |
| 6D | 6 AI Software Solution Builder | Inefficiency Detection Agent | Find repetitive, manual or bottleneck steps in workflows. | 6C | Medium | Pending |
| 6E | 6 AI Software Solution Builder | Software Opportunity Generator | Generate several organization-specific automation opportunities. | 6D, 5C | Medium | Pending |
| 6F | 6 AI Software Solution Builder | Opportunity prioritization | Rank opportunities transparently. | 6E | Small | Pending |
| 6G | 6 AI Software Solution Builder | Software Solution Builder (blueprint) | Produce a customized software blueprint for accepted opportunities. | 6F | Medium | Pending |
| 6H | 6 AI Software Solution Builder | Automation workflow designer | Show current versus proposed workflow per blueprint. | 6G | Medium | Pending |
| 6I | 6 AI Software Solution Builder | Workload impact and cost estimator | Honest, range-based estimates. | 6H, 5E | Medium | Pending |
| 6J | 6 AI Software Solution Builder | Guardrail linter | Block unsafe or unsupported claims in client-facing text. | 3E, 3B | Medium | Pending |
| 6K | 6 AI Software Solution Builder | Proposal Generator | Client-friendly proposal and a one-page summary. | 6I, 6J, 6H | Medium | Pending |
| 6L | 6 AI Software Solution Builder | Proposal export | HTML and PDF output of a proposal. | 6K | Small | Pending |
| 6M | 6 AI Software Solution Builder | Builder run API | Trigger and track each builder stage independently. | 6K | Medium | Pending |
| 6N | 6 AI Software Solution Builder | Builder UI | Guide the owner through the builder. | 6M, 4G | Medium | Pending |
| 6O | 6 AI Software Solution Builder | Proposal UI and approval | Review, edit and approve proposals. | 6N, 6L | Medium | Pending |
| 6P | 6 AI Software Solution Builder | Builder evaluation suite | Measure builder quality before relying on it. | 6K, 3F | Medium | Pending |
| 7A | 7 Basic Leads and CRM | Lead models and stage rules | Lead records with enforced stage transitions. | 2A | Small | Pending |
| 7B | 7 Basic Leads and CRM | Lead API and automatic stage hooks | Manage leads and move them automatically where it is safe. | 7A, 2B, 4D | Medium | Pending |
| 7C | 7 Basic Leads and CRM | Pipeline UI | Kanban and table views of the pipeline. | 7B, 2D | Medium | Pending |
| 8A | 8 Outreach Foundation | Suppression and consent service | One authority on whether anyone may be contacted. | 2A, 1I | Medium | Pending |
| 8B | 8 Outreach Foundation | Communication data model | Unified conversation and message records. | 2A, 7A | Medium | Pending |
| 8C | 8 Outreach Foundation | Campaign model and API | Campaigns with eligibility-checked targets. | 8A, 8B, 2B | Medium | Pending |
| 8D | 8 Outreach Foundation | Campaign UI | Create and monitor campaigns. | 8C, 2C | Medium | Pending |
| 8E | 8 Outreach Foundation | Outreach message agent | Personalized first-touch drafts that respect the facts. | 6K, 6J, 5C, 3F | Medium | Pending |
| 8F | 8 Outreach Foundation | Draft approval workflow | Nothing is sent without owner approval in the MVP. | 8E, 8C, 6J | Medium | Pending |
| 8G | 8 Outreach Foundation | Send policy engine | A single place that decides whether a message may go out. | 8F, 8A, 8B | Medium | Pending |
| 9A | 9 Email Channel | Email provider abstraction and dev sink | Send email safely in development. | 8G, 1J, 1B | Medium | Pending |
| 9B | 9 Email Channel | Production email adapter | One real provider behind the interface. | 9A | Medium | Pending |
| 9C | 9 Email Channel | Email address validation | Avoid sending to bad addresses. | 2B | Small | Pending |
| 9D | 9 Email Channel | Unsubscribe flow | One-click opt-out that actually stops outreach. | 9A, 8A | Medium | Pending |
| 9E | 9 Email Channel | Bounce and complaint handling | Learn from bounces and complaints automatically. | 9B, 8A | Medium | Pending |
| 9F | 9 Email Channel | Email authentication checker and guide | Prove SPF, DKIM and DMARC are in place before real campaigns. | 9B | Small | Pending |
| 9G | 9 Email Channel | Inbound email ingestion | Capture replies into conversations. | 9A, 8B | Medium | Pending |
| 9H | 9 Email Channel | Deliverability metrics and health gate | Pause sending automatically when reputation is at risk. | 9E, 8G | Medium | Pending |
| 10A | 10 WhatsApp Channel | WhatsApp provider abstraction and webhook | Receive and verify WhatsApp events. | 8B, 1C | Medium | Pending |
| 10B | 10 WhatsApp Channel | WhatsApp templates | Manage Meta-approved templates. | 10A | Medium | Pending |
| 10C | 10 WhatsApp Channel | WhatsApp outbound with permission gating | Send only where the rules allow, and create manual tasks otherwise. | 10B, 8G, 8A | Medium | Pending |
| 10D | 10 WhatsApp Channel | WhatsApp inbound and opt-out | Capture replies and honor stop requests. | 10C | Medium | Pending |
| 11A | 11 Conversation Intelligence | Threading and identity resolution | Every inbound message lands on the right contact, organization and conversation. | 9G, 10D | Medium | Pending |
| 11B | 11 Conversation Intelligence | Response classification agent | Label each inbound message reliably. | 3F, 11A | Medium | Pending |
| 11C | 11 Conversation Intelligence | Opt-out and decline handler | Stop outreach immediately and correctly. | 11B, 8A, 7B | Small | Pending |
| 11D | 11 Conversation Intelligence | Conversation memory | Compact, accurate context for each conversation. | 11A, 3D | Medium | Pending |
| 11E | 11 Conversation Intelligence | Response generation agent | Draft grounded replies, never guess. | 11D, 5C, 8F, 6J | Medium | Pending |
| 11F | 11 Conversation Intelligence | Objection handling pack | Approved responses to common objections. | 5E, 11B | Small | Pending |
| 11G | 11 Conversation Intelligence | Unified communications UI | One inbox for every channel. | 11E, 8F, 11A, 1E | Medium | Pending |
| 12A | 12 Human Intervention | Lead qualification agent | Decide when the owner must step in. | 11B, 7B | Medium | Pending |
| 12B | 12 Human Intervention | Intervention and notification models | Store escalations and notifications. | 12A, 1I | Medium | Pending |
| 12C | 12 Human Intervention | Handover packet generator | Give the owner everything needed in one view. | 12B, 11D, 6K | Medium | Pending |
| 12D | 12 Human Intervention | Realtime infrastructure | Push events to the browser. | 1H, 1J | Medium | Pending |
| 12E | 12 Human Intervention | Notification delivery | Reach the owner reliably. | 12B, 12D, 9A | Medium | Pending |
| 12F | 12 Human Intervention | Intervention UI and AI pause | Handle escalations from one queue. | 12C, 12E, 11G | Medium | Pending |
| 12G | 12 Human Intervention | Demo scheduling | Record and communicate demos. | 12F, 7B | Small | Pending |
| 13A | 13 LangGraph Orchestration | LangGraph foundation | Prove graphs, checkpoints and human interrupts work in this codebase. | 3D, 1J | Medium | Pending |
| 13B | 13 LangGraph Orchestration | Research subgraph | Orchestrate research without duplicating logic. | 13A, 4F | Small | Pending |
| 13C | 13 LangGraph Orchestration | Builder subgraph | Chain the builder stages with review gates. | 13A, 6K | Medium | Pending |
| 13D | 13 LangGraph Orchestration | Conversation subgraph | Route each inbound message correctly. | 13A, 12C, 11E, 11C | Medium | Pending |
| 13E | 13 LangGraph Orchestration | Top-level pipeline and controls | Run the whole organization pipeline with safe controls. | 13B, 13C, 13D, 8G | Medium | Pending |
| 13F | 13 LangGraph Orchestration | Agent execution monitor UI | See what agents are doing. | 13E, 12D | Medium | Pending |
| 14A | 14 MVP Integration and Release | Overview dashboard | Show MVP metrics. | 7B, 9H, 12B | Medium | Pending |
| 14B | 14 MVP Integration and Release | Settings and integrations page | See and test every integration without exposing keys. | 9F, 10A, 12E | Medium | Pending |
| 14C | 14 MVP Integration and Release | Agent management | Control agents without code changes. | 3D, 5D, 3C | Medium | Pending |
| 14D | 14 MVP Integration and Release | Backend end-to-end test | One automated scenario covering the MVP success criteria. | 13E, 12F | Medium | Pending |
| 14E | 14 MVP Integration and Release | UI end-to-end tests | Protect the main user journey. | 14D, 13F, 6O, 11G, 12F | Medium | Pending |
| 14F | 14 MVP Integration and Release | Security smoke and tenant isolation suite | Verify the MVP can be trusted with real data. | 14D | Medium | Pending |
| 14G | 14 MVP Integration and Release | MVP pilot and release checklist | Prove the MVP on real, low-risk data. | 14E, 14F, 14B | Medium | Pending |
| 15A | 15 Security and Production (post-MVP) | Role-based access control | Enforce who may do what. | 14F | Medium | Pending |
| 15B | 15 Security and Production (post-MVP) | Audit logging | Tamper-evident record of sensitive actions. | 15A | Medium | Pending |
| 15C | 15 Security and Production (post-MVP) | Data protection and privacy | Protect personal data and support deletion. | 15A | Medium | Pending |
| 15D | 15 Security and Production (post-MVP) | Rate limiting and error handling | Resist abuse and degrade gracefully. | 14F | Medium | Pending |
| 15E | 15 Security and Production (post-MVP) | Observability | Know when something is wrong. | 14G | Medium | Pending |
| 15F | 15 Security and Production (post-MVP) | Containerization and CI/CD | Reproducible builds and deploys. | 15E | Medium | Pending |
| 15G | 15 Security and Production (post-MVP) | Cloud deployment | Staging then production environment. | 15F | Medium | Pending |
| 15H | 15 Security and Production (post-MVP) | Backup and recovery | Be able to restore. | 15G | Medium | Pending |
| 15I | 15 Security and Production (post-MVP) | Production readiness review | Go or no-go checklist. | 15H, 15D, 15C, 15B | Medium | Pending |
| 16A | 16 Voice Agent (post-MVP) | Voice compliance and provider decision | Decide whether and how voice may be done lawfully and affordably. | 14G | Small | Pending |
| 16B | 16 Voice Agent (post-MVP) | Voice abstraction, data model and consent gates | Calls pass the same policy gate as every other channel. | 16A, 8G | Medium | Pending |
| 16C | 16 Voice Agent (post-MVP) | Voice conversation logic | A safe call script tested without telephony. | 16B, 11E, 3F | Medium | Pending |
| 16D | 16 Voice Agent (post-MVP) | Provider integration and test calls | Real calls to your own phones. | 16C | Medium | Pending |
| 16E | 16 Voice Agent (post-MVP) | Post-call pipeline | Calls feed the same intelligence as messages. | 16D, 12A | Medium | Pending |
| 16F | 16 Voice Agent (post-MVP) | Voice UI | Review calls. | 16E, 11G | Small | Pending |
| 17A | 17 Additional Channels (post-MVP) | SMS channel | Compliant SMS outreach. | 14G, 8G | Medium | Pending |
| 17B | 17 Additional Channels (post-MVP) | Website contact forms (human-assisted) | Prepare form enquiries without automating submission. | 8F, 14G | Small | Pending |
| 17C | 17 Additional Channels (post-MVP) | LinkedIn (human-assisted) | Support manual LinkedIn outreach. | 17B | Small | Pending |
| 17D | 17 Additional Channels (post-MVP) | Facebook and Instagram messaging | Handle inbound business-page conversations. | 10D, 11A | Medium | Pending |
| 18A | 18 Clients, Projects and Support (post-MVP) | Lead to client conversion | Convert without losing history. | 7B, 12G | Medium | Pending |
| 18B | 18 Clients, Projects and Support (post-MVP) | Client profile UI | See each client's story. | 18A, 2D | Medium | Pending |
| 18C | 18 Clients, Projects and Support (post-MVP) | Client feedback and testimonials | Keep verified feedback separate from internal opinions. | 18B | Medium | Pending |
| 18D | 18 Clients, Projects and Support (post-MVP) | Projects and milestones | Track delivery. | 18A, 6G | Medium | Pending |
| 18E | 18 Clients, Projects and Support (post-MVP) | Invoices and payments | Record billing manually. | 18D, 15A | Medium | Pending |
| 18F | 18 Clients, Projects and Support (post-MVP) | Support and maintenance | Handle tickets and renewals. | 18D, 12B | Medium | Pending |
| 18G | 18 Clients, Projects and Support (post-MVP) | Client Success Agent and client memory | Use history instead of starting from zero. | 18F, 18C, 5C, 3F | Medium | Pending |
| 18H | 18 Clients, Projects and Support (post-MVP) | Existing-client routing | Treat clients differently from prospects. | 18G, 13D | Medium | Pending |
| 19A | 19 Analytics and Optimization (post-MVP) | Campaign and channel analytics | Funnel and response analytics. | 14G | Medium | Pending |
| 19B | 19 Analytics and Optimization (post-MVP) | Cost tracking | Know the cost per prospect and per client. | 19A, 3D | Medium | Pending |
| 19C | 19 Analytics and Optimization (post-MVP) | Agent and builder performance | Measure quality over time. | 19A, 18D | Medium | Pending |
| 19D | 19 Analytics and Optimization (post-MVP) | Analytics UI | View and export analytics. | 19B, 19C | Medium | Pending |
| 19E | 19 Analytics and Optimization (post-MVP) | System monitoring view | Operational health in the dashboard. | 15E, 19B | Small | Pending |

## MVP milestones

| Milestone | Focus | Subphases | Status |
|---|---|---|---|
| M1 | Foundation | 1A, 1B, 1C, 1D, 1E, 1F, 1G, 1H, 1I, 1J, 1K | In Progress |
| M2 | Organizations (manual path) | 2A, 2B, 2C, 2D, 2E, 2F, 2G | Pending |
| M3 | AI platform core | 3A, 3B, 3C, 3D, 3E, 3F | Pending |
| M4 | Organization intelligence | 4A, 4B, 4C, 4D, 4E, 4F, 4G | Pending |
| M5 | Knowledge base and industry packs | 5A, 5B, 5C, 5D, 5E | Pending |
| M6 | AI Software Solution Builder | 6A, 6B, 6C, 6D, 6E, 6F, 6G, 6H, 6I, 6J, 6K, 6L, 6M, 6N, 6O, 6P | Pending |
| M7 | Basic lead CRM | 7A, 7B, 7C | Pending |
| M8 | Discovery (optional before pilot) | 2H, 2I, 2J | Pending |
| M9 | Outreach and channels | 8A, 8B, 8C, 8D, 8E, 8F, 8G, 9A, 9B, 9C, 9D, 9E, 9F, 9G, 9H, 10A, 10B, 10C, 10D | Pending |
| M10 | Conversations and human intervention | 11A, 11B, 11C, 11D, 11E, 11F, 11G, 12A, 12B, 12C, 12D, 12E, 12F, 12G | Pending |
| M11 | Orchestration and release | 13A, 13B, 13C, 13D, 13E, 13F, 14A, 14B, 14C, 14D, 14E, 14F, 14G | Pending |

## Blocked or deferred items

| ID | Reason | Date |
|---|---|---|
| | | |

## Change log

| Date | ID | Change |
|---|---|---|
| 2026-12-10 | 1A | Audit written (docs/REPO_AUDIT.md): no application code existed. Created backend/, frontend/, infra/, knowledge/; moved roadmap and tracker to docs/; added docs/ARCHITECTURE.md, .editorconfig, extended .gitignore, Makefile with placeholder `make check` (repo hygiene until 1K). Note: the full product README referenced by the roadmap is not in the repo. |
| 2026-12-10 | 1B | Added infra/docker-compose.yml (postgres:16 512m, redis:7 128m, mailpit 64m, named volumes, healthchecks), infra/.env.example, docs/DEV_SETUP.md, Makefile targets infra-up/down/reset/verify. Status Partial: compose file validated as YAML only; "services healthy" and the psql/redis-cli/Mailpit checks still need a run on a machine with Docker. |
| 2026-12-10 | 1B | Verified on the owner's Mac: `make infra-up` healthy and `make infra-verify` prints postgres, redis and mailpit ok. Marked Done. Local note: ports 5432 and 5433 were taken by other projects, so the owner's git-ignored infra/.env uses POSTGRES_PORT=5434. |
| 2026-12-10 | 1C | Added backend/ FastAPI skeleton: app factory, pydantic-settings config with fail-fast required vars, JSON/text logging, error envelope handlers, in-process event dispatcher (core/events.py), GET /health and /version, 13 pytest tests, backend/.env.example, Makefile targets backend-install/dev/test. Verified in a Linux sandbox: tests green, server starts, /health returns 200, missing env exits with a readable message. |
| 2026-12-10 | 1D | Added async SQLAlchemy engine and session dependency (app/db/session.py), Base and Model with UUID id and created_at/updated_at (app/db/base.py), Alembic async setup with an empty baseline migration, GET /health/db (503 error envelope when Postgres is down), Makefile targets db-migrate/db-downgrade/db-revision, and a separate auto-created `<db>_test` database with per-test rollback fixtures. Verified on the owner's Mac: upgrade, downgrade and upgrade again succeed, 18 tests pass, ruff clean, /health/db returns ok and returns 503 with Postgres stopped. Marked Done. |
| 2026-12-10 | 1G | Added users table and migration, argon2 password hashing, JWT access tokens (PyJWT), POST /auth/login, GET /auth/me, get_current_user dependency (api/deps.py), `make create-user` CLI, JWT settings (dev default rejected in production). No sign-up route. Verified on the owner's Mac: all tests pass including wrong password, unknown email, inactive user, expired token, forged token and no-hash-in-response; manual login and /auth/me checked with curl. Marked Done. |
| 2026-12-10 | 1I | Added workspaces and workspace_members tables, TenantScopedMixin (non-null indexed workspace_id), scoped_select/get_scoped helpers, get_current_workspace dependency (X-Workspace-Id header or first membership, membership always checked), GET /workspaces/current, `make create-user` now creates a default workspace, `make backfill-workspaces` for existing users, tenancy section in docs/ARCHITECTURE.md. Verified on the owner's Mac: isolation, cross-workspace 404 helper, non-member 403, foreign-workspace 403, null workspace_id rejected, migration up/down/up, live /workspaces/current check. Marked Done. |
| 2026-12-10 | 1J | Added ARQ worker (`make worker`), workspace-scoped jobs table with status, progress, result, error, attempts and max_tries, handler registry (`@job`), runner with retry and backoff, enqueue_job(), GET /jobs/{id}, echo and always_fail sample jobs, `make job-demo`. Verified on the owner's Mac: migration up/down/up, tests green, and a live run with the worker: echo job succeeded, always_fail retried 3 times then stored its error. Marked Done. |
| 2026-12-10 | 1E | Scaffolded frontend/ (Next.js 15.5.29 App Router, TypeScript, Tailwind 3, shadcn/ui config with hand-written Button and `cn`), light and dark theme tokens, AppShell and Sidebar driven by `src/config/navigation.ts` (13 sections), PagePlaceholder, 13 placeholder routes under `src/app/(dashboard)/`, drawer navigation below the md breakpoint, Makefile targets frontend-install/dev/lint/typecheck/build/check. Verified in a Linux sandbox: lint, typecheck and build pass; all 13 routes return 200 from `next start`, each with 13 links and the active link marked. Status Partial: the responsive collapse and drawer still need a look in a real browser. create-next-app pinned Next 15.1.6, which has critical advisories, so it was upgraded to 15.5.29; `npm audit` still reports a postcss copy bundled inside Next (build-time only; fixed only by moving to Next 16). Tracker progress count corrected from 3 to 7 (1A, 1B, 1C, 1D, 1G, 1I, 1J were already Done). |
| 2026-12-10 | 1F | CORS was already configured from 1C (`CORS_ORIGINS`), so added backend/tests/test_cors.py (allowed origin, unknown origin gets no header, preflight, comma-separated list). Added frontend/src/lib/api.ts (single typed client: base URL from NEXT_PUBLIC_API_URL, timeout, `ApiError` parsed from the `{error:{code,message}}` envelope, network failures as status 0), BackendStatusBadge (polls /health every 15s, shows checking, online or offline) on the Overview page, frontend/.env.example (and a `.gitignore` exception so it can be committed). Verified in a Linux sandbox: CORS and health tests pass, ruff clean, frontend lint, typecheck and build pass, and a live uvicorn returned the CORS header for http://localhost:3000, none for another origin, and the error envelope for an unknown route. Status Partial: the green and red badge states still need a look in the owner's browser (see docs/DEV_SETUP.md). |
| 2026-12-10 | 1K | Added `make check` as the single gate: repo hygiene, ruff lint and format check, mypy (lenient, config in backend/pyproject.toml), backend tests, then frontend Prettier check, ESLint, typecheck and build. Added Prettier and eslint-config-prettier to the frontend and formatted the 1E/1F files once (formatting only). Fixed 10 mypy errors in scripts/job_demo.py and scripts/run_worker.py (a None guard and one targeted ignore). Added .github/workflows/ci.yml (repo, backend and frontend jobs; backend runs against Postgres 16 and Redis 7 service containers and runs migrations up, down, up before pytest) and .pre-commit-config.yaml (basic hygiene hooks plus local ruff and Prettier hooks; Alembic and frontend/public are excluded). Verified in a Linux sandbox with real Postgres: `make check` exits 0 (55 backend tests pass), actionlint accepts the workflow, `pre-commit run --all-files` passes and fixes a deliberately bad file. Status Partial: CI has not run on GitHub yet. To finish, push, confirm the Actions run is green, then push a deliberately failing test on a throwaway branch and confirm CI turns red. |
| 2026-12-10 | 1H | Added login page, Next route handlers (login, logout, session-expired) that set an httpOnly session cookie, middleware route protection, server-side session validation in the dashboard layout, and a user menu with sign out. Verified on the owner's Mac: redirect to /login when signed out, login lands on the dashboard, cookie is HttpOnly, localStorage empty, dashboard blocked after logout. Marked Done. |
| 2026-12-10 | 2A | Added organizations and organization_contacts models (workspace-scoped), partial unique index on (workspace_id, normalized_domain), an Alembic migration, and model tests for duplicate domains, cross-workspace domains, cascade delete, defaults and scoped selects. Verified on the owner's Mac: migration up/down/up, tests green. Marked Done. |
| 2026-12-10 | 2B | Added the organization and contact API (CRUD, filtered and paginated list, archive/unarchive, contact sub-routes), services/normalization.py (name, website/domain, E.164 phone, email), DEFAULT_PHONE_REGION setting, organization.created and organization.updated events, and the phonenumbers dependency. Verified on the owner's Mac: API and normalization tests green, OpenAPI lists all routes. Marked Done. |
| 2026-12-10 | 2C | Added the organizations list page: TanStack Query provider, /api/organizations route handler that forwards the session cookie as a bearer token, features/organizations api and OrganizationsTable (debounced search, state/industry/source filters, sort, pagination, loading, empty and error states), filters synced to URL. Verified on the owner's Mac against the real API with seeded data. Marked Done. |
| 2026-12-10 | 2D | Added organization create and edit forms (react-hook-form + zod, server errors shown on fields), the organization profile page with Overview, Contacts and stub tabs, contacts add/edit/delete, archive and unarchive, and a generic cookie-forwarding proxy for the organizations API. Verified on the owner's Mac against the real API. Marked Done. |
| 2026-12-10 | 2E | CSV import: template download, file upload with column mapping, preview, commit as a background job, error CSV, row cap. Verified on the owner's Mac: make check green (114 tests). Marked Done. |
| 2026-12-11 | 4B | Added integrations/search (SearchProvider contract and registry, SearchRun call and cost counter with SEARCH_MAX_CALLS_PER_RUN cap, deterministic fake provider, Tavily adapter chosen for its free tier of 1,000 credits a month with key in TAVILY_API_KEY only), services/org_search.find_org_pages (queries from name and city, own domain first when known, canonical de-duplication, own_site/directory/other labels, inferred domain reported but never saved, early stop), `make search`, docs/SEARCH_SETUP.md and an ARCHITECTURE section. Verified in a Linux sandbox: 36 new tests with a mocked Tavily transport, full backend suite (409 passed), ruff and mypy pass. Status Partial: the manual run against a known school with a real Tavily key (docs/SEARCH_SETUP.md section 4) is still to do. |
| 2026-12-11 | 4C | Added the Org Research Agent's page extraction (app/agents/org_research/extract.py, prompt org_research v1): twelve claim categories, verbatim excerpt required, post-check that demotes a claim to unverified (excerpt dropped, confidence capped at 0.3) when its excerpt is not literally on the page or a phone or email in it is not on the page; page text capped by RESEARCH_PAGE_MAX_CHARS; run_page_extraction as tracked agent `org_research.extract`. Eval suite org_research_extract (100% with the fake provider). Verified: unit, replay and DB tests green. Status Partial: the replay cassette tests/fixtures/llm/org_research/extract_sunrise_public_school.json was seeded from hand-written replies through the fake provider because no GROQ_API_KEY is set; re-record with `make test-record k=test_replayed_school` and run `make eval p=groq s=org_research_extract`. |
| 2026-12-11 | 4D | Added organization_research and organization_profiles tables and research_claims.research_id (migration 3464a7544d5e), services/research.py (domain from the website or inferred by search with a warning, same-domain page planning by priority words, RESEARCH_MAX_PAGES cap, per-page failures recorded without failing the run, budget stop, cross-page claim merging, reviewed claims kept across re-runs, current-claims view, parent and child agent executions, run cost and pages recorded, research.completed event), job research_organization (max_tries=1), API under /organizations/{id}/research (start, overview, runs, run detail, claims), merge handlers for runs and profiles. Verified: 27 pipeline tests (page cap, failing page, re-run keeps previous runs, budget, event, API, scoping, merge and undo), migrations down and up, `make check` green. Marked Done. |
| 2026-12-11 | 4E | Added knowledge/taxonomy.yaml and services/taxonomy.py, classify agent (prompt org_research_classify v1, agent `org_research.classify`) with post-checks (unknown when an industry is uncited, below 0.5 confidence or not in the taxonomy; uncited Known points moved to Assumed; size range rules; maturity needs cited signals), no model call below RESEARCH_CLASSIFY_MIN_CLAIMS, results and confidence stored on organization_profiles (migration b253f7e955f9), Assumed points stored as assumption claims. Added pyyaml. Eval suite org_research_classify (100% with the fake provider). Verified: 22 unit and replay tests, pipeline tests. Status Partial: the replay cassette classify_sunrise_public_school.json was also seeded from a hand-written reply; re-record with `make test-record k=test_replayed_school_classifies` and run `make eval p=groq s=org_research_classify`. |
| 2026-12-11 | 4F | Added services/research_validation.py: claim flags (research_claims.flags, migration 6a8a33b9d408) for missing excerpts, invalid email and phone, conflicting phones (all flagged), phone differing from the saved one, conflicting founding years and sizes, and one model contradiction check per run (prompt org_research_validate v1, RESEARCH_LLM_CONTRADICTION_CHECK); profile issues and confidence; needs-confirmation list and PATCH review endpoint under /organizations/{id}/research; staleness after RESEARCH_STALE_AFTER_DAYS. Verified: tests for two conflicting phones both flagged, confirmed claims surviving a re-run, review scoping, stale flag, confidence ordering. Marked Done. |
| 2026-12-11 | 4G | Added the Research tab (frontend/src/features/research): run button with live status and progress (polling), failed-run, warnings and stale banners, profile card (industry, size, digital maturity and signals, confidence, issues, Known and Assumed), claims grouped by status with Sourced, Inferred, Assumption, Unverified, Confirmed and Rejected badges, excerpts, source links and reasons, Confirm, Reject, Reopen and Edit controls, a needs-confirmation filter, and run history with per-page outcomes. Verified: `make check` green (Prettier, ESLint, typecheck, build). Status Partial: not yet looked at in a browser. To finish, with a real LLM_PROVIDER and `make worker` running, run research on an organization, check the claims appear, and confirm one to see its badge change. |
| 2026-12-11 | 5A | Added Qdrant 1.15.4 to infra/docker-compose.yml (mem_limit 768m, localhost only, telemetry off) and to CI as a service; VectorStore contract with qdrant (REST) and memory adapters, workspace_id required on every call, stamped into every payload, added to every filter, forged payload and caller workspace filters refused, empty delete filters refused; EmbeddingProvider contract with fake (hashed bag of words) and openai (any OpenAI-compatible API, batching, retries, cost) adapters; collection naming <prefix>_<purpose>_<model>_<dimensions> documented in ARCHITECTURE.md. Memory check recorded in docs/KNOWLEDGE_SETUP.md (about 160 MB idle, 220 MB after the test suite). Verified: tests/test_vector_store.py, every contract test on memory and real Qdrant (workspace A never sees B), `make check` green. Marked Done. |
| 2026-12-11 | 5B | Added knowledge_documents (migration 7cb288e9cf19), services/knowledge_files.py (md, txt, text PDF via pypdf; scanned, encrypted, binary and oversized files refused), heading-aware services/chunking.py (KNOWLEDGE_CHUNK_CHARS and KNOWLEDGE_CHUNK_OVERLAP), services/knowledge.py and job ingest_document (deterministic point ids, leftover chunks removed, approval synced after indexing, failures retried then recorded), API /knowledge/documents (upload, list, read, reindex, approval, delete). Added pypdf. Verified: unapproved document returns no chunks, deleting removes its vectors, re-ingest is idempotent, on memory and real Qdrant; API tests; migrations down and up. Marked Done. |
| 2026-12-11 | 5C | Added services/retrieval.py and POST /knowledge/search: approved-only search with doc_type and industry (plus generic) filters, every hit re-checked against Postgres (approved, indexed version), KNOWLEDGE_MIN_SCORE threshold (tunable per request), citations, answerable flag with reason no_knowledge or below_threshold and near misses. Verified: known FAQ question returns the right chunk, off-topic question is not answerable, threshold tunable, cross-tenant leak test green on memory and real Qdrant. Marked Done. |
| 2026-12-11 | 5D | Added Agent Management landing (/agents) and the Knowledge page (/agents/knowledge): provider status, upload form, document list with indexing status (polled), searchable and approval badges, needs-reindex, Approve/Unapprove, Reindex and Delete with confirmation, and a test-question box with answerable banner, chunks, citations, scores and near misses; proxy /api/knowledge/[...path]. Verified: upload, approve, query, unapprove flow through the API tests; `make check` green (Prettier, ESLint, typecheck, build). Status Partial: not yet looked at in a browser; run the manual check in docs/KNOWLEDGE_SETUP.md section 5. |
| 2026-12-11 | 5E | Added knowledge/packs/{education,media_creator,generic}/pack.yaml, services/industry_packs.py (strict validation, generic fallback, new industry is a new folder), GET /industry-packs and /industry-packs/{industry} labelled as hypotheses, knowledge/company templates (profile, services, pricing policy, security and privacy, FAQ, Institute OS capabilities, case studies) with TODO markers, services/company_knowledge.py and `make knowledge-import` (skips TODO files, idempotent, re-approval on change), docs/KNOWLEDGE_SETUP.md. Verified: loader rejects 13 kinds of malformed pack, API labels hypotheses, import tests; `make knowledge-import` against the dev database skips all seven templates. Status Partial: the owner has to fill at least services, pricing policy and FAQ, then run `make knowledge-import` and approve them. |
