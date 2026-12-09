# ClientOS AI — Implementation Roadmap

> Planning document only. No application code was written or changed to produce it. Every subphase below is sized for one focused implementation session and is meant to be given to Claude one at a time.

**Totals:** 19 phases, 136 subphases (104 MVP, 32 post-MVP). No subphase is rated Large; if one turns out larger than expected, split it as described in section 6.

## Contents

- 1. Starting point and assumptions
- 2. Architecture decisions and deviations from the README
- 3. Development environment and cost constraints
- 4. Phase overview
- 5. Dependency map
- 6. Development workflow
- 7. Detailed subphases
- 8. MVP implementation sequence
- 9. Risk and complexity assessment
- 10. External services and API dependencies
- 11. README coverage verification
- 12. Recommended first subphase

## 1. Starting point and assumptions

- Only the README was available when this roadmap was written. The repository itself was not provided, so nothing could be inspected and **no feature is assumed to exist**. Every subphase is written as if its files are new.
- Subphase **1A** performs the real audit. If the repository already contains code, 1A records what is implemented, partial or missing in `docs/REPO_AUDIT.md`, and the tracker status of the affected subphases is changed to `Partial` or `Done` only after its verification steps pass.
- Where a task says "Create" and the file already exists, modify it instead and keep existing behavior working.
- The README technology stack is kept as proposed: Next.js, TypeScript, Tailwind, shadcn/ui, FastAPI, LangGraph, PostgreSQL, Redis, Qdrant.

## 2. Architecture decisions and deviations from the README

Everything here is either a clarification of the README or an explained addition.

| Decision | What | Why |
|---|---|---|
| Modular monolith | One FastAPI application plus one ARQ worker; LangGraph runs inside them. No microservices. | README prefers a monolith unless a strong reason exists; none does. |
| Async end to end | Async SQLAlchemy, async HTTP clients, async jobs. | LLM, search and provider calls are I/O-bound. |
| Tenancy from day one (addition) | `workspaces`, `workspace_members` and a mandatory `workspace_id` on every business table (1I). | Not in the README entity list, but retrofitting multi-tenant isolation later is risky and expensive. Costs one small subphase now. |
| Evidence and claim model (addition) | `research_claims` with status sourced, inferred, assumption, unverified, confirmed, rejected (3E). | The README requires separating verified facts from assumptions; this makes it a data rule rather than a prompt wish. |
| One active lead per organization | Pipeline stage lives on `leads`, not on `organizations`. | Avoids two competing state fields; conversion to client keeps the lead history. |
| Single send path | All outbound messages pass `dispatch_message()` and the send policy engine (8G). | Guarantees consent, frequency, quiet hours and opt-outs apply to every channel. |
| Approval required, draft-only AI | Outbound messages and AI replies need owner approval in the MVP. | README keeps humans in control; autonomy can be raised later per agent (14C). |
| Agents first, LangGraph later | Phases 4-12 build agents as plain service functions with replay tests; Phase 13 wraps them in graphs. | Matches the required order and keeps graphs thin and debuggable. |
| ARQ for jobs | Redis-based async job runner instead of Celery. | Lighter on an 8GB laptop and native to async code. |
| Qdrant behind an interface | Vector store and embedding providers are replaceable (5A). | README names Qdrant; if laptop memory is tight, a pgvector adapter can replace it without touching callers. |
| Provider interfaces everywhere | LLM, embeddings, vector store, discovery, search, email, WhatsApp, voice. | README requires replaceable integrations. |
| Human-assisted channels | LinkedIn, website forms and cold WhatsApp become drafted tasks for the owner (10C, 17B, 17C). | These platforms restrict automated or unsolicited messaging; the README itself says some channels may need human-assisted workflows. |
| Phase order differs from README | AI platform core (3) and knowledge base (5) come before the builder; basic CRM (7) comes before outreach; voice moves after the MVP; client management moves after the MVP. | Dependencies and the README MVP scope require it. Mapping table is in section 11. |
| In-process domain events | Small event dispatcher (1C) for organization.created, research.completed, message.received. | Lets later modules react without circular imports. |

### Architecture diagram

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

## 3. Development environment and cost constraints

- **Laptop budget (MacBook M2 Air, 8GB):** cap Docker Desktop at about 3GB. Planned container limits: Postgres 512MB, Redis 128MB, Mailpit 64MB, Qdrant 768MB (added in 5A). The backend, worker and Next.js dev server run on the host. Do not run local language models; use hosted APIs. Run browser end-to-end tests (14E) only when needed.
- **Keep Qdrant off until Phase 5** so Phases 1-4 run with a lighter stack.
- **API cost control:** use a fast low-cost model during development, rely on record-and-replay tests (3F), enforce the daily AI budget (3D), page cap (4D) and discovery cost cap (2I).
- **Safety in development:** the recipient allow-list guard (9A) stops accidental real emails; WhatsApp and voice use fake providers until a subphase explicitly says otherwise.

## 4. Phase overview

| Phase | Name | Goal | Subphases | Count |
|---|---|---|---|---|
| 1 | Foundation | Working monorepo: backend, frontend, database, auth, tenancy, job runner, CI. | 1A-1K | 11 |
| 2 | Organization Management | Organizations and contacts: manual entry, import, duplicates, discovery. | 2A-2J | 10 |
| 3 | AI Platform Core | Shared building blocks every agent uses: LLM access, structured output, prompts, logging, evidence, test harness. | 3A-3F | 6 |
| 4 | Organization Intelligence | Research organizations from public sources with sourced, validated claims. | 4A-4G | 7 |
| 5 | Knowledge Base and RAG | Approved company knowledge, industry packs and retrieval. | 5A-5E | 5 |
| 6 | AI Software Solution Builder | Workflows, inefficiencies, opportunities, blueprints, impact estimates and proposals, each stage separately testable. | 6A-6P | 16 |
| 7 | Basic Leads and CRM | Lead pipeline with the 11 stages and a full activity timeline. | 7A-7C | 3 |
| 8 | Outreach Foundation | Consent, communication data model, campaigns, message generation, approval and send policy. | 8A-8G | 7 |
| 9 | Email Channel | Sending, validation, unsubscribe, bounces, authentication and inbound replies. | 9A-9H | 8 |
| 10 | WhatsApp Channel | Official WhatsApp Business Platform with permission-aware sending. | 10A-10D | 4 |
| 11 | Conversation Intelligence | Understand replies, remember context, draft grounded answers. | 11A-11G | 7 |
| 12 | Human Intervention | Escalation, handover packets, notifications, realtime updates, demos. | 12A-12G | 7 |
| 13 | LangGraph Orchestration | Wrap tested agents into resumable graphs with human gates. | 13A-13F | 6 |
| 14 | MVP Integration and Release | Dashboard, settings, agent control, end-to-end tests, security smoke and a pilot. | 14A-14G | 7 |
| 15 | Security and Production (post-MVP) | Roles, privacy, audit, limits, observability, deployment, backup, readiness. | 15A-15I | 9 |
| 16 | Voice Agent (post-MVP) | AI voice calls with strict compliance gates. | 16A-16F | 6 |
| 17 | Additional Channels (post-MVP) | SMS, forms, LinkedIn, Facebook and Instagram within each platform's rules. | 17A-17D | 4 |
| 18 | Clients, Projects and Support (post-MVP) | Convert leads, keep relationship history, deliver and support projects. | 18A-18H | 8 |
| 19 | Analytics and Optimization (post-MVP) | Campaign, cost and agent performance analytics. | 19A-19E | 5 |

## 5. Dependency map

### Phase-level dependencies

Generated from the subphase dependencies (redundant arrows removed).

```mermaid
flowchart TD
    P1["1. Foundation"]
    P2["2. Organization Management"]
    P3["3. AI Platform Core"]
    P4["4. Organization Intelligence"]
    P5["5. Knowledge Base and RAG"]
    P6["6. AI Software Solution Builder"]
    P7["7. Basic Leads and CRM"]
    P8["8. Outreach Foundation"]
    P9["9. Email Channel"]
    P10["10. WhatsApp Channel"]
    P11["11. Conversation Intelligence"]
    P12["12. Human Intervention"]
    P13["13. LangGraph Orchestration"]
    P14["14. MVP Integration and Release"]
    P15["15. Security and Production<br/>post-MVP"]
    P16["16. Voice Agent<br/>post-MVP"]
    P17["17. Additional Channels<br/>post-MVP"]
    P18["18. Clients, Projects and Support<br/>post-MVP"]
    P19["19. Analytics and Optimization<br/>post-MVP"]
    P1 --> P2
    P2 --> P3
    P3 --> P4
    P4 --> P5
    P5 --> P6
    P4 --> P7
    P6 --> P8
    P7 --> P8
    P8 --> P9
    P8 --> P10
    P9 --> P11
    P10 --> P11
    P11 --> P12
    P12 --> P13
    P13 --> P14
    P14 --> P15
    P14 --> P16
    P14 --> P17
    P15 --> P18
    P18 --> P19
```

### Longest dependency chain to MVP release (critical path)

1A → 1B → 1D → 1G → 1I → 3D → 3E → 4C → 4D → 4E → 5E → 6B → 6C → 6D → 6E → 6F → 6G → 6H → 6I → 6K → 8E → 8F → 8G → 9A → 9G → 11A → 11B → 12A → 12B → 12C → 13D → 13E → 14D → 14E → 14G

Repository audit and structure → Local infrastructure (Docker Compose) → Database layer and migrations → Authentication backend → Workspace tenancy foundation → Agent execution logging and budgets → Evidence and claim model → Page claim extraction → Research pipeline → Industry classification and context summary → Industry packs and company knowledge seed → Workflow Discovery Agent → Workflow review API → Inefficiency Detection Agent → Software Opportunity Generator → Opportunity prioritization → Software Solution Builder (blueprint) → Automation workflow designer → Workload impact and cost estimator → Proposal Generator → Outreach message agent → Draft approval workflow → Send policy engine → Email provider abstraction and dev sink → Inbound email ingestion → Threading and identity resolution → Response classification agent → Lead qualification agent → Intervention and notification models → Handover packet generator → Conversation subgraph → Top-level pipeline and controls → Backend end-to-end test → UI end-to-end tests → MVP pilot and release checklist

### What can run in parallel

Subphases in the same wave have no dependency on each other, so they can be built in any order or by different people. Solo, treat waves as a menu.

| Wave | Subphases |
|---|---|
| Wave 0 | 1A |
| Wave 1 | 1B, 1C, 1E |
| Wave 2 | 1D, 1F, 3A, 3C |
| Wave 3 | 1G, 1K, 3B, 4A |
| Wave 4 | 1H, 1I, 3F |
| Wave 5 | 1J, 2A, 3D, 5A |
| Wave 6 | 2B, 3E, 4B, 5B, 7A, 8A, 12D, 13A |
| Wave 7 | 2C, 2E, 2F, 2H, 4C, 5C, 6A, 6J, 8B, 9C |
| Wave 8 | 2D, 2I, 4D, 5D, 8C, 10A |
| Wave 9 | 2G, 2J, 4E, 7B, 8D, 10B, 14C |
| Wave 10 | 4F, 5E, 7C |
| Wave 11 | 4G, 6B, 13B |
| Wave 12 | 6C |
| Wave 13 | 6D |
| Wave 14 | 6E |
| Wave 15 | 6F |
| Wave 16 | 6G |
| Wave 17 | 6H |
| Wave 18 | 6I |
| Wave 19 | 6K |
| Wave 20 | 6L, 6M, 6P, 8E, 13C |
| Wave 21 | 6N, 8F |
| Wave 22 | 6O, 8G |
| Wave 23 | 9A, 10C |
| Wave 24 | 9B, 9D, 9G, 10D |
| Wave 25 | 9E, 9F, 11A |
| Wave 26 | 9H, 11B, 11D |
| Wave 27 | 11C, 11E, 11F, 12A |
| Wave 28 | 11G, 12B |
| Wave 29 | 12C, 12E, 14A |
| Wave 30 | 12F, 13D, 14B |
| Wave 31 | 12G, 13E |
| Wave 32 | 13F, 14D |
| Wave 33 | 14E, 14F |
| Wave 34 | 14G |

Practical parallel tracks after Phase 1: (a) organizations UI work (2C-2D) alongside AI core (3A-3F); (b) Qdrant and knowledge work (5A-5C) alongside research (4A-4D); (c) email hardening items 9C, 9F and the WhatsApp setup guide 10A can proceed while campaign UI work happens. **Strictly sequential spines:** 6A→6K (builder stages), 8A→8G→9A (consent before any send), 11A→11B→12A→12C (reply to handover), 13A→13E (orchestration last).

## 6. Development workflow

Implement exactly one subphase at a time. For each subphase Claude must:

1. Select the next `Pending` subphase whose dependencies are all `Done`.
2. Inspect the current codebase and `docs/REPO_AUDIT.md`.
3. Check dependencies and existing implementation; report any mismatch before coding.
4. Implement only the selected subphase, touching only the files its tasks name (plus necessary imports).
5. Write or update tests as listed under Testing and verification.
6. Run `make check` and the subphase-specific checks.
7. Fix errors introduced by the change.
8. Update documentation (`docs/ARCHITECTURE.md`, setup guides, `.env.example`).
9. Update `docs/IMPLEMENTATION_TRACKER.md`.
10. Summarize completed work, test results and remaining issues.

Rules: never skip tests silently; never mark a subphase `Done` unless every completion criterion is checked; if a check cannot run (for example a missing API key), mark the subphase `Blocked` and say why. If a subphase proves larger than one session, stop, split it into `<ID>.1`, `<ID>.2` in both documents, and continue with the first piece.

Allowed statuses: `Pending`, `In Progress`, `Blocked`, `Partial`, `Done`, `Deferred`.

Kickoff prompt to reuse:

```text
Implement subphase <ID> from docs/IMPLEMENTATION_ROADMAP.md.
Follow the development workflow in section 6. Read the subphase entry, inspect the repo,
confirm its dependencies are Done in docs/IMPLEMENTATION_TRACKER.md, implement only this subphase,
run the listed tests plus make check, update docs and the tracker, then summarize.
Do not start any other subphase.
```

## 7. Detailed subphases

Each entry follows the required structure A-H. File paths assume the layout created in 1A: `backend/app/{core,db,models,schemas,api,services,agents,integrations,jobs,graphs,prompts}`, `backend/tests`, `frontend/src`, `infra/`, `knowledge/`, `docs/`.

### Phase 1 — Foundation

*Goal:* Working monorepo: backend, frontend, database, auth, tenancy, job runner, CI.

#### 1A — Repository audit and structure
**Complexity:** Small · **Depends on:** None · **Release:** MVP

**A. Objective:** Establish a verified baseline of what exists in the repo and fix the monorepo layout.

**B. Scope:** *Included:* Audit, folder skeleton, ignore files, docs skeleton. *Excluded:* Any application code.

**C. Implementation tasks:**
1. Inspect the repo tree and record in docs/REPO_AUDIT.md which README modules (A-K) are implemented, partial or missing
2. Create layout: backend/, frontend/, infra/, docs/, knowledge/
3. Add .gitignore (env files, node_modules, venv, data volumes) and .editorconfig
4. Create docs/ARCHITECTURE.md recording the decisions in roadmap section 2
5. Place the roadmap and tracker in docs/

**D. Dependencies:** None

**E. Expected output:** Clean layout plus docs/REPO_AUDIT.md.

**F. Testing and verification:**
- git status is clean after commit
- REPO_AUDIT.md lists every README module with a status backed by a file path or the word "absent"

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Audit written
- [ ] Layout created
- [ ] No secrets or build artifacts tracked
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 1B — Local infrastructure (Docker Compose)
**Complexity:** Small · **Depends on:** 1A (Repository audit and structure) · **Release:** MVP

**A. Objective:** One-command local Postgres, Redis and a fake SMTP inbox, sized for 8GB RAM.

**B. Scope:** *Included:* infra/docker-compose.yml with postgres:16, redis:7, mailpit; memory limits; named volumes; Makefile targets. *Excluded:* Qdrant (added in 5A), app containers.

**C. Implementation tasks:**
1. Create infra/docker-compose.yml with mem_limit per service (Postgres 512m, Redis 128m, Mailpit 64m)
2. Add Makefile targets infra-up, infra-down, infra-reset
3. Add infra/.env.example with ports and dev-only credentials
4. Document Docker Desktop memory cap (about 3GB) in docs/DEV_SETUP.md

**D. Dependencies:** 1A (Repository audit and structure)

**E. Expected output:** make infra-up starts all three services.

**F. Testing and verification:**
- psql connects and SELECT 1 returns 1
- redis-cli ping returns PONG
- Mailpit UI loads on port 8025

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Services healthy
- [ ] Memory limits set
- [ ] Setup doc written
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 1C — Backend skeleton (FastAPI)
**Complexity:** Small · **Depends on:** 1A (Repository audit and structure) · **Release:** MVP

**A. Objective:** A runnable, configurable FastAPI service with health endpoints.

**B. Scope:** *Included:* App factory, pydantic-settings config, structured logging, error handler, in-process domain event dispatcher (backend/app/core/events.py), pytest. *Excluded:* Database, auth, any business endpoints.

**C. Implementation tasks:**
1. Create backend/pyproject.toml (uv or poetry), backend/app/main.py, core/config.py, core/logging.py, core/events.py
2. Add GET /health and GET /version
3. Add global exception handler with a stable error envelope {error: {code, message}}
4. Create backend/tests/test_health.py

**D. Dependencies:** 1A (Repository audit and structure)

**E. Expected output:** uvicorn serves the API.

**F. Testing and verification:**
- pytest passes
- GET /health returns 200
- Missing required env var fails fast with a readable message

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Server starts
- [ ] Tests green
- [ ] .env.example lists every variable
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 1D — Database layer and migrations
**Complexity:** Small · **Depends on:** 1B (Local infrastructure (Docker Compose)), 1C (Backend skeleton (FastAPI)) · **Release:** MVP

**A. Objective:** Async SQLAlchemy plus Alembic wired to Postgres with a reusable base model.

**B. Scope:** *Included:* Engine and session dependency, Base (UUID primary key, created_at, updated_at), Alembic baseline, test database fixture. *Excluded:* Any business tables.

**C. Implementation tasks:**
1. Create backend/app/db/session.py and db/base.py
2. Init backend/alembic and make env.py read settings
3. Add GET /health/db
4. Add pytest fixture using a separate test database with per-test rollback

**D. Dependencies:** 1B (Local infrastructure (Docker Compose)), 1C (Backend skeleton (FastAPI))

**E. Expected output:** Migrations run; DB health check works.

**F. Testing and verification:**
- alembic upgrade head then downgrade base both succeed
- /health/db returns ok with Postgres up and a clear error when down

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Baseline migration committed
- [ ] Test DB fixture works
- [ ] Migration commands documented
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 1E — Frontend skeleton and app shell
**Complexity:** Medium · **Depends on:** 1A (Repository audit and structure) · **Release:** MVP

**A. Objective:** Next.js dashboard shell containing all 13 navigation sections as placeholders.

**B. Scope:** *Included:* Next.js App Router, TypeScript, Tailwind, shadcn/ui init, responsive sidebar, 13 placeholder routes, theme tokens. *Excluded:* API calls, auth, real pages.

**C. Implementation tasks:**
1. Scaffold frontend/ with Next.js and TypeScript
2. Install Tailwind and initialise shadcn/ui
3. Create frontend/src/components/layout/Sidebar.tsx and AppShell.tsx with the 13 README sections
4. Create placeholder pages under frontend/src/app/(dashboard)/<section>/page.tsx
5. Add a reusable PagePlaceholder component

**D. Dependencies:** 1A (Repository audit and structure)

**E. Expected output:** Navigable empty dashboard.

**F. Testing and verification:**
- npm run lint, typecheck and build all pass
- Every sidebar link renders
- Sidebar collapses below tablet width

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] 13 routes render
- [ ] Build passes
- [ ] Responsive check done
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 1F — Frontend-backend connectivity
**Complexity:** Small · **Depends on:** 1C (Backend skeleton (FastAPI)), 1E (Frontend skeleton and app shell) · **Release:** MVP

**A. Objective:** Frontend talks to the backend through one typed API client.

**B. Scope:** *Included:* CORS, API client wrapper, env var, health badge. *Excluded:* Auth headers, data pages.

**C. Implementation tasks:**
1. Configure CORS in backend/app/main.py from settings
2. Create frontend/src/lib/api.ts (fetch wrapper, error envelope parsing)
3. Add NEXT_PUBLIC_API_URL to frontend/.env.example
4. Show a backend status badge on the Overview page

**D. Dependencies:** 1C (Backend skeleton (FastAPI)), 1E (Frontend skeleton and app shell)

**E. Expected output:** Overview shows backend status.

**F. Testing and verification:**
- Badge is green with backend running
- Badge turns red after stopping the backend
- No CORS errors in the browser console

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Client used by badge
- [ ] CORS limited to configured origins
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 1G — Authentication backend
**Complexity:** Medium · **Depends on:** 1D (Database layer and migrations) · **Release:** MVP

**A. Objective:** Secure single-owner login with JWT sessions.

**B. Scope:** *Included:* users table, password hashing (argon2), login, /auth/me, current-user dependency, CLI to create the first user. *Excluded:* Public sign-up, roles and permissions (15A), OAuth.

**C. Implementation tasks:**
1. Create models/user.py, schemas/auth.py, services/auth.py, api/auth.py
2. Alembic migration for users
3. Add CLI backend/scripts/create_user.py
4. Add get_current_user dependency
5. Add tests for success, wrong password, inactive user, expired token

**D. Dependencies:** 1D (Database layer and migrations)

**E. Expected output:** POST /auth/login and GET /auth/me work.

**F. Testing and verification:**
- Wrong credentials give 401 with a generic message
- Password hash never appears in any response
- Expired token gives 401

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Migration applied
- [ ] Tests green
- [ ] No sign-up route exists
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 1H — Authentication frontend
**Complexity:** Small · **Depends on:** 1F (Frontend-backend connectivity), 1G (Authentication backend) · **Release:** MVP

**A. Objective:** Login flow and protected dashboard routes.

**B. Scope:** *Included:* Login page, session handling (httpOnly cookie), route protection, logout, user menu. *Excluded:* Registration, password reset.

**C. Implementation tasks:**
1. Create frontend/src/app/login/page.tsx
2. Add Next.js middleware protecting dashboard routes
3. Store the session in an httpOnly cookie via a route handler or backend Set-Cookie
4. Add logout and a user menu in the app shell

**D. Dependencies:** 1F (Frontend-backend connectivity), 1G (Authentication backend)

**E. Expected output:** Only logged-in users reach the dashboard.

**F. Testing and verification:**
- Unauthenticated visit redirects to /login
- Login lands on the dashboard
- After logout the dashboard is blocked

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Redirects work
- [ ] Token not in localStorage
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 1I — Workspace tenancy foundation
**Complexity:** Medium · **Depends on:** 1G (Authentication backend) · **Release:** MVP

**A. Objective:** Every business table is workspace-scoped from day one so multi-tenant isolation is not a retrofit.

**B. Scope:** *Included:* workspaces, workspace_members, TenantScopedMixin (non-null indexed workspace_id), scoped query helper, current-workspace dependency. *Excluded:* Roles and permission matrix (15A), billing, workspace switching UI.

**C. Implementation tasks:**
1. Create models/workspace.py with migration
2. Add TenantScopedMixin in db/base.py
3. Add services/tenancy.py (scoped select helper, get_current_workspace dependency)
4. Make create_user.py create the default workspace and membership
5. Add a dummy scoped model in tests to prove isolation

**D. Dependencies:** 1G (Authentication backend)

**E. Expected output:** Tenancy primitives every later model reuses.

**F. Testing and verification:**
- Test: rows created in workspace A are invisible to workspace B through the helper
- Request without a workspace membership is rejected

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Mixin documented in docs/ARCHITECTURE.md
- [ ] Isolation test green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 1J — Background job runner
**Complexity:** Medium · **Depends on:** 1B (Local infrastructure (Docker Compose)), 1D (Database layer and migrations), 1I (Workspace tenancy foundation) · **Release:** MVP

**A. Objective:** Reliable asynchronous jobs with visible status, used by research, imports, sends and agents.

**B. Scope:** *Included:* ARQ worker, jobs table, enqueue helper, status endpoint, retry policy, sample job. *Excluded:* Real business jobs, LangGraph.

**C. Implementation tasks:**
1. Add backend/app/jobs/worker.py (ARQ settings) and jobs/registry.py
2. Create models/job.py (type, status, progress, payload, result, error, workspace_id) with migration
3. Add services/jobs.py enqueue_job() and api/jobs.py GET /jobs/{id}
4. Add echo and always-fail sample jobs
5. Add make worker

**D. Dependencies:** 1B (Local infrastructure (Docker Compose)), 1D (Database layer and migrations), 1I (Workspace tenancy foundation)

**E. Expected output:** Jobs can be queued, observed and retried.

**F. Testing and verification:**
- Echo job moves queued, running, succeeded
- Failing job retries N times then stores its error
- Job from workspace A is not readable from workspace B

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Worker runs on the laptop within memory limits
- [ ] Status API tested
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 1K — Test, lint and CI baseline
**Complexity:** Small · **Depends on:** 1D (Database layer and migrations), 1E (Frontend skeleton and app shell) · **Release:** MVP

**A. Objective:** One command and one CI workflow that gate every later subphase.

**B. Scope:** *Included:* ruff, mypy (lenient), pytest config, eslint, prettier, make check, GitHub Actions, pre-commit. *Excluded:* Deployment pipelines (15F).

**C. Implementation tasks:**
1. Configure ruff and mypy in backend/pyproject.toml
2. Add make check running backend lint, tests and frontend lint, typecheck, build
3. Add .github/workflows/ci.yml with Postgres and Redis services
4. Add .pre-commit-config.yaml

**D. Dependencies:** 1D (Database layer and migrations), 1E (Frontend skeleton and app shell)

**E. Expected output:** make check and a green CI run.

**F. Testing and verification:**
- make check passes locally
- Pushing a failing test turns CI red

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] CI green on main
- [ ] Contribution steps in docs/DEV_SETUP.md
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

### Phase 2 — Organization Management

*Goal:* Organizations and contacts: manual entry, import, duplicates, discovery.

#### 2A — Organization data models
**Complexity:** Small · **Depends on:** 1I (Workspace tenancy foundation) · **Release:** MVP

**A. Objective:** Canonical organization and contact tables.

**B. Scope:** *Included:* organizations, organization_contacts, normalization fields, migration. *Excluded:* API, profile or research tables.

**C. Implementation tasks:**
1. Create models/organization.py (name, normalized_name, industry, website, normalized_domain, country, state, city, address, phone_e164, source, source_ref, notes, archived_at)
2. Create models/organization_contact.py (name, role, email, phone, source, is_publicly_listed, is_decision_maker, email_validity)
3. Add partial unique index on (workspace_id, normalized_domain)
4. Write migration and model tests

**D. Dependencies:** 1I (Workspace tenancy foundation)

**E. Expected output:** Tables exist with constraints.

**F. Testing and verification:**
- Same domain twice in one workspace is rejected
- Same domain in another workspace is allowed
- Deleting an organization removes its contacts

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Migration up and down both work
- [ ] Tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 2B — Organization and contact API
**Complexity:** Medium · **Depends on:** 2A (Organization data models) · **Release:** MVP

**A. Objective:** Workspace-scoped CRUD for organizations and contacts.

**B. Scope:** *Included:* Endpoints, pagination, search, filters, URL and phone normalization, domain event emission. *Excluded:* Duplicate checks (2F), UI.

**C. Implementation tasks:**
1. Create schemas/organization.py and api/organizations.py
2. Implement list with q, state, industry, source filters, sort and pagination
3. Implement contacts sub-routes
4. Add services/normalization.py (domain, phone via phonenumbers)
5. Emit organization.created and organization.updated events

**D. Dependencies:** 2A (Organization data models)

**E. Expected output:** Full organization API.

**F. Testing and verification:**
- Cross-workspace id returns 404
- Pagination and filters return correct subsets
- Invalid website or phone returns 422

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] API tests green
- [ ] OpenAPI shows all routes
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 2C — Organizations list UI
**Complexity:** Medium · **Depends on:** 1H (Authentication frontend), 2B (Organization and contact API) · **Release:** MVP

**A. Objective:** Searchable, filterable organization table.

**B. Scope:** *Included:* Data table, search, filters, pagination, loading, empty and error states. *Excluded:* Create or edit forms.

**C. Implementation tasks:**
1. Add TanStack Query provider
2. Create frontend/src/features/organizations/api.ts and OrganizationsTable.tsx
3. Wire the Organizations page
4. Sync filters to URL query parameters

**D. Dependencies:** 1H (Authentication frontend), 2B (Organization and contact API)

**E. Expected output:** Working Organizations page.

**F. Testing and verification:**
- Typing in search narrows rows
- Filters and page survive a refresh
- Empty state shown for no results

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Page works against real API
- [ ] Typecheck passes
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 2D — Organization forms and profile shell
**Complexity:** Medium · **Depends on:** 2C (Organizations list UI) · **Release:** MVP

**A. Objective:** Create and edit organizations, and an organization profile page with tab placeholders.

**B. Scope:** *Included:* Form with validation, profile page, contacts management. *Excluded:* Research, solutions, communications and lead tab contents.

**C. Implementation tasks:**
1. Create OrganizationForm.tsx (react-hook-form plus zod)
2. Create app/(dashboard)/organizations/[id]/page.tsx with tabs Overview, Contacts, Research, Solutions, Communications, Lead
3. Implement contacts add, edit, delete
4. Add archive action

**D. Dependencies:** 2C (Organizations list UI)

**E. Expected output:** Manual organization entry works end to end.

**F. Testing and verification:**
- Create then edit then archive an organization
- Server validation errors appear next to fields

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Forms validated
- [ ] Tabs exist as stubs
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 2E — CSV import
**Complexity:** Medium · **Depends on:** 2B (Organization and contact API), 1J (Background job runner) · **Release:** MVP

**A. Objective:** Bulk-load organizations from a CSV with preview and error report.

**B. Scope:** *Included:* Upload, column mapping, validation, dry-run preview, commit as a job, error CSV, 5000-row cap, minimal UI. *Excluded:* Duplicate resolution (2F), directory scraping.

**C. Implementation tasks:**
1. Create services/csv_import.py and api/imports.py
2. Add template CSV download
3. Implement dry-run returning per-row validation
4. Implement commit as a job writing results to jobs.result
5. Add import dialog in the Organizations page

**D. Dependencies:** 2B (Organization and contact API), 1J (Background job runner)

**E. Expected output:** CSV import works.

**F. Testing and verification:**
- A 3-row CSV with one invalid row imports 2 and reports 1
- Re-running reports rows as existing, not silently creating copies (full detection arrives in 2F)

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Error report downloadable
- [ ] Row cap enforced
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 2F — Duplicate detection
**Complexity:** Medium · **Depends on:** 2B (Organization and contact API) · **Release:** MVP

**A. Objective:** Surface likely duplicate organizations without ever merging automatically.

**B. Scope:** *Included:* Detection service (exact domain, phone, normalized name plus city fuzzy match), scores with reasons, warnings in create and import. *Excluded:* Merge itself (2G).

**C. Implementation tasks:**
1. Create services/duplicates.py using rapidfuzz
2. Add GET /organizations/{id}/duplicates and POST /organizations/check-duplicates
3. Hook warnings into create API and CSV import preview
4. Add fixtures of tricky name pairs

**D. Dependencies:** 2B (Organization and contact API)

**E. Expected output:** Duplicate candidates with reasons.

**F. Testing and verification:**
- "ABC Public School, Patna" matches "A.B.C. Public School Patna"
- Different cities do not match on name alone
- Same domain always flagged

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Thresholds configurable
- [ ] Test fixtures documented
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 2G — Duplicate merge workflow
**Complexity:** Medium · **Depends on:** 2F (Duplicate detection), 2D (Organization forms and profile shell) · **Release:** MVP

**A. Objective:** Safe, auditable merge of two organizations.

**B. Scope:** *Included:* Merge API, side-by-side UI, organization_merges record, alias domains, soft-delete of loser, merge registry that later modules extend. *Excluded:* Automatic merging.

**C. Implementation tasks:**
1. Create models/organization_merge.py with migration
2. Create services/merge.py with a registry where each module registers how to re-point its organization_id
3. Add POST /organizations/{id}/merge
4. Build merge dialog in the UI
5. Add a test that fails when a table with organization_id has no registered merge handler

**D. Dependencies:** 2F (Duplicate detection), 2D (Organization forms and profile shell)

**E. Expected output:** Merge with history.

**F. Testing and verification:**
- Contacts are combined without duplicates
- Loser remains retrievable as merged
- Registry test fails if a new table is forgotten

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Merge reversible by record
- [ ] Registry test in CI
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 2H — Discovery provider interface
**Complexity:** Small · **Depends on:** 2B (Organization and contact API), 1J (Background job runner) · **Release:** MVP

**A. Objective:** A provider-agnostic discovery contract with a fake provider for tests.

**B. Scope:** *Included:* DiscoveryCriteria schema, DiscoveryProvider protocol, registry, fake provider, discovery_runs table. *Excluded:* Real provider, UI.

**C. Implementation tasks:**
1. Create integrations/discovery/base.py and fake.py
2. Create schemas/discovery.py (industry, location, target_type, keywords, quantity)
3. Create models/discovery_run.py with migration
4. Register providers by name from config

**D. Dependencies:** 2B (Organization and contact API), 1J (Background job runner)

**E. Expected output:** Interface plus fake provider.

**F. Testing and verification:**
- Fake provider returns deterministic organizations for given criteria
- Unknown provider name raises a clear error

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Contract documented
- [ ] Tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 2I — Google Places discovery adapter
**Complexity:** Medium · **Depends on:** 2H (Discovery provider interface) · **Release:** MVP

**A. Objective:** First real discovery source with strict cost control.

**B. Scope:** *Included:* Places API text search and details, field masks, per-run cost cap, backoff, mapping to the contract. *Excluded:* Scraping any site, UI.

**C. Implementation tasks:**
1. Create integrations/discovery/google_places.py
2. Request only needed fields and count calls per run
3. Enforce max_cost and max_results per run
4. Store place_id and source attribution
5. Record a manual-test script in docs/DISCOVERY_SETUP.md

**D. Dependencies:** 2H (Discovery provider interface)

**E. Expected output:** Real discovery results behind the same interface.

**F. Testing and verification:**
- Mocked-HTTP unit tests for mapping and cost cap
- One manual run for "private schools, Patna" returns plausible organizations

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Terms-of-service constraints on caching noted in docs
- [ ] API key via env only
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 2J — Discovery job and UI
**Complexity:** Medium · **Depends on:** 2I (Google Places discovery adapter), 2F (Duplicate detection), 2C (Organizations list UI) · **Release:** MVP

**A. Objective:** Run discovery from the dashboard and review what was found.

**B. Scope:** *Included:* Discovery job, dedupe on insert, progress, run history, criteria form. *Excluded:* Auto-research of results, campaign creation.

**C. Implementation tasks:**
1. Create jobs/discovery.py (provider, dedupe through 2F, insert with source=discovery)
2. Add POST /discovery/runs and GET /discovery/runs
3. Build the criteria form and run list in the Organizations page
4. Stop when target quantity or cost cap is reached

**D. Dependencies:** 2I (Google Places discovery adapter), 2F (Duplicate detection), 2C (Organizations list UI)

**E. Expected output:** Discovery runs from the UI.

**F. Testing and verification:**
- Run with the fake provider adds N organizations and skips duplicates
- Cost cap stops a run early with a clear status

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Run counts (found, new, duplicate) shown
- [ ] Job failures visible
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 3 — AI Platform Core

*Goal:* Shared building blocks every agent uses: LLM access, structured output, prompts, logging, evidence, test harness.

#### 3A — LLM provider abstraction
**Complexity:** Medium · **Depends on:** 1C (Backend skeleton (FastAPI)) · **Release:** MVP

**A. Objective:** One interface for model providers with usage tracking.

**B. Scope:** *Included:* LLMClient protocol, model tier aliases (fast, smart), one real adapter plus fake, retries and timeouts, token usage. *Excluded:* Structured output (3B), agents.

**C. Implementation tasks:**
1. Create integrations/llm/base.py, fake.py and one real adapter (the provider you already hold a key for; a low-cost fast model is advised for development)
2. Map tier aliases to concrete models in config
3. Implement retry with backoff on rate-limit and 5xx
4. Return usage (input and output tokens) and cost estimate

**D. Dependencies:** 1C (Backend skeleton (FastAPI))

**E. Expected output:** generate() works with real and fake providers.

**F. Testing and verification:**
- Fake provider returns scripted text
- Simulated 429 retries then succeeds
- One manual real call returns text and usage

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Switching provider needs only config
- [ ] No API key in logs
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 3B — Structured output layer
**Complexity:** Medium · **Depends on:** 3A (LLM provider abstraction) · **Release:** MVP

**A. Objective:** Typed, validated LLM outputs with automatic repair.

**B. Scope:** *Included:* run_structured(schema), JSON-mode or tool-call use where supported, validation, up to 2 repair retries, typed errors. *Excluded:* Prompts (3C), agents.

**C. Implementation tasks:**
1. Create integrations/llm/structured.py
2. Feed validation errors back for repair attempts
3. Define LLMOutputInvalid and LLMRefused errors
4. Add scripted-output tests including malformed JSON

**D. Dependencies:** 3A (LLM provider abstraction)

**E. Expected output:** Pydantic-validated results from any provider.

**F. Testing and verification:**
- Malformed then valid scripted output succeeds on attempt 2
- Persistently invalid output raises LLMOutputInvalid

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Retry cap enforced
- [ ] Raw output retained for debugging
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 3C — Prompt registry
**Complexity:** Small · **Depends on:** 1C (Backend skeleton (FastAPI)) · **Release:** MVP

**A. Objective:** Versioned prompts stored as files.

**B. Scope:** *Included:* backend/app/prompts/<agent>/v1.md with Jinja2, loader, version pinning, content hash, variable checks. *Excluded:* Writing real agent prompts.

**C. Implementation tasks:**
1. Create core/prompts.py loader
2. Create the folder convention with one example prompt
3. Fail on missing or extra variables
4. Add golden-render tests

**D. Dependencies:** 1C (Backend skeleton (FastAPI))

**E. Expected output:** Prompts loaded by name and version.

**F. Testing and verification:**
- Missing variable raises an error
- Changing a prompt file changes its hash

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Convention documented
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 3D — Agent execution logging and budgets
**Complexity:** Medium · **Depends on:** 3A (LLM provider abstraction), 3C (Prompt registry), 1I (Workspace tenancy foundation) · **Release:** MVP

**A. Objective:** Every agent call is recorded and cost-capped.

**B. Scope:** *Included:* agent_executions table, track_execution context manager, daily budget cap, list API. *Excluded:* Execution UI (13F).

**C. Implementation tasks:**
1. Create models/agent_execution.py (agent, prompt version and hash, model, status, tokens, cost, latency, error, entity refs, parent id) with migration
2. Create services/agent_tracking.py
3. Add WORKSPACE_DAILY_AI_BUDGET and raise BudgetExceeded
4. Add GET /agent-executions

**D. Dependencies:** 3A (LLM provider abstraction), 3C (Prompt registry), 1I (Workspace tenancy foundation)

**E. Expected output:** Auditable agent runs.

**F. Testing and verification:**
- Successful and failed calls both create rows
- Exceeding the budget blocks the next call

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Cost visible per call
- [ ] Budget configurable
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 3E — Evidence and claim model
**Complexity:** Medium · **Depends on:** 3D (Agent execution logging and budgets), 2A (Organization data models) · **Release:** MVP

**A. Objective:** Make "fact versus assumption" a first-class data concept.

**B. Scope:** *Included:* research_claims table, Claim schema for agent outputs, status lifecycle, API. *Excluded:* Extraction (4C), UI (4G).

**C. Implementation tasks:**
1. Create models/research_claim.py (subject type and id, claim_text, category, status: sourced, inferred, assumption, unverified, confirmed, rejected; confidence; source_url; source_excerpt; execution id; confirmed_by) with migration
2. Create schemas/claims.py
3. Rule: a claim without a source must be inferred, assumption or unverified
4. Add list and patch API

**D. Dependencies:** 3D (Agent execution logging and budgets), 2A (Organization data models)

**E. Expected output:** Shared claim contract.

**F. Testing and verification:**
- Creating a "sourced" claim without a URL fails
- Only a user action can set "confirmed"

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Status rules documented in docs/ARCHITECTURE.md
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 3F — Agent test harness
**Complexity:** Medium · **Depends on:** 3B (Structured output layer) · **Release:** MVP

**A. Objective:** Repeatable tests and evaluations for LLM behavior.

**B. Scope:** *Included:* Sample organization fixtures, record and replay of real LLM calls, eval runner, per-agent test convention. *Excluded:* Agent logic.

**C. Implementation tasks:**
1. Create backend/tests/fixtures/orgs/ with 3 sample organizations (a private school, a YouTube channel, a small clinic) including saved page text
2. Create tests/helpers/fake_llm.py (scripted playback) and opt-in --record mode
3. Create backend/evals/run.py writing a report to backend/evals/reports/
4. Add make eval

**D. Dependencies:** 3B (Structured output layer)

**E. Expected output:** Harness all agents will use.

**F. Testing and verification:**
- Replay mode makes tests deterministic and offline
- make eval runs with the fake provider

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Convention documented
- [ ] Fixtures committed
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 4 — Organization Intelligence

*Goal:* Research organizations from public sources with sourced, validated claims.

#### 4A — Web fetch tool
**Complexity:** Medium · **Depends on:** 1D (Database layer and migrations) · **Release:** MVP

**A. Objective:** Safe page fetching with extraction and caching.

**B. Scope:** *Included:* fetch_page, SSRF protection, robots.txt, timeouts, size cap, per-domain rate limit, text extraction, fetched_pages cache. *Excluded:* JavaScript rendering, search.

**C. Implementation tasks:**
1. Create integrations/web/fetcher.py (httpx)
2. Block private and loopback addresses and non-http schemes
3. Honor robots.txt and set a descriptive User-Agent
4. Extract clean text, title and links (trafilatura)
5. Create models/fetched_page.py with migration

**D. Dependencies:** 1D (Database layer and migrations)

**E. Expected output:** Cached clean text for any public URL.

**F. Testing and verification:**
- Request to 127.0.0.1 is rejected
- Disallowed robots path is skipped
- Second fetch hits the cache

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Limits configurable
- [ ] Tests use a local HTTP fixture server
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 4B — Search tool
**Complexity:** Small · **Depends on:** 1C (Backend skeleton (FastAPI)), 2A (Organization data models) · **Release:** MVP

**A. Objective:** Find an organization's own pages through a search API.

**B. Scope:** *Included:* SearchProvider interface, one adapter plus fake, find_org_pages, cost counter. *Excluded:* Crawling.

**C. Implementation tasks:**
1. Create integrations/search/base.py, fake.py and one adapter (a provider with a free tier, chosen by the owner)
2. Create services/org_search.py building queries from name and city
3. Count calls per run

**D. Dependencies:** 1C (Backend skeleton (FastAPI)), 2A (Organization data models)

**E. Expected output:** Candidate URLs for an organization.

**F. Testing and verification:**
- Fake provider returns fixed URLs
- Real adapter returns a website for a known school in a manual test

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Call counts exposed
- [ ] Key via env only
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 4C — Page claim extraction
**Complexity:** Medium · **Depends on:** 3B (Structured output layer), 3C (Prompt registry), 3E (Evidence and claim model), 4A (Web fetch tool) · **Release:** MVP

**A. Objective:** Turn one page into sourced claims.

**B. Scope:** *Included:* Org Research Agent core for a single page, verbatim excerpt requirement, post-validation. *Excluded:* Multi-page crawling (4D).

**C. Implementation tasks:**
1. Create agents/org_research/extract.py and prompts/org_research/v1.md
2. Output schema: list of Claim (services, departments, contact channels, digital tools, size hints)
3. Post-check that each excerpt literally appears in the page text, otherwise demote to unverified
4. Add replay tests on fixture pages

**D. Dependencies:** 3B (Structured output layer), 3C (Prompt registry), 3E (Evidence and claim model), 4A (Web fetch tool)

**E. Expected output:** Claims with source URL and excerpt.

**F. Testing and verification:**
- Fabricated excerpt is demoted
- Fixture school page yields name, services and contact claims

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Agent registered in tracking
- [ ] Replay tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 4D — Research pipeline
**Complexity:** Medium · **Depends on:** 4C (Page claim extraction), 4B (Search tool), 1J (Background job runner) · **Release:** MVP

**A. Objective:** Bounded multi-page research run for one organization.

**B. Scope:** *Included:* research job, page prioritization, merge and dedupe of claims, organization_profiles and organization_research tables, idempotent re-runs, research.completed event. *Excluded:* Industry classification (4E), validation rules (4F).

**C. Implementation tasks:**
1. Create models/organization_profile.py and organization_research.py with migration
2. Create jobs/research_organization.py (max 8 pages, same-domain, prefer about, contact, services, admissions)
3. Merge duplicate claims across pages
4. Each run creates a new organization_research record and keeps old ones
5. Emit research.completed

**D. Dependencies:** 4C (Page claim extraction), 4B (Search tool), 1J (Background job runner)

**E. Expected output:** Claims and run record per organization.

**F. Testing and verification:**
- Fixture run completes within the page cap
- A failing page does not fail the run
- Re-run keeps previous run data

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Run cost and pages recorded
- [ ] Event emitted
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 4E — Industry classification and context summary
**Complexity:** Medium · **Depends on:** 4D (Research pipeline), 3E (Evidence and claim model) · **Release:** MVP

**A. Objective:** Classify the organization and write a short context summary that separates known from assumed.

**B. Scope:** *Included:* Taxonomy file, classifier, size estimate with range, digital-maturity signals, summary. *Excluded:* Workflow discovery.

**C. Implementation tasks:**
1. Create knowledge/taxonomy.yaml (industries and sub-industries plus unknown)
2. Create agents/org_research/classify.py and prompts
3. Write results to organization_profiles
4. Summary has two sections: Known (sourced) and Assumed

**D. Dependencies:** 4D (Research pipeline), 3E (Evidence and claim model)

**E. Expected output:** Profile with industry and context.

**F. Testing and verification:**
- Fixture school classifies as education
- Insufficient data yields "unknown", not a guess

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Confidence stored
- [ ] Replay tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 4F — Validation and uncertainty handling
**Complexity:** Medium · **Depends on:** 4E (Industry classification and context summary), 3E (Evidence and claim model) · **Release:** MVP

**A. Objective:** Catch weak or contradictory research and put humans in the loop.

**B. Scope:** *Included:* Deterministic checks, contradiction detection, confidence aggregation, needs-confirmation list, claim confirm, reject and edit API, staleness flag. *Excluded:* UI.

**C. Implementation tasks:**
1. Create services/research_validation.py (site reachable, email and phone format, excerpt present)
2. Detect contradictory claims (rules first, LLM comparison second)
3. Compute profile confidence
4. Add PATCH endpoints to confirm, reject or edit claims and POST to re-run
5. Flag research older than N days

**D. Dependencies:** 4E (Industry classification and context summary), 3E (Evidence and claim model)

**E. Expected output:** Validated, reviewable research.

**F. Testing and verification:**
- Two conflicting phone claims are both flagged
- Confirmed claims survive re-run

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Needs-confirmation list available via API
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 4G — Research UI
**Complexity:** Medium · **Depends on:** 4F (Validation and uncertainty handling), 2D (Organization forms and profile shell) · **Release:** MVP

**A. Objective:** Review research in the organization profile.

**B. Scope:** *Included:* Research tab, run button, job progress, claims table, confirm, reject, edit, run history, status badges. *Excluded:* Builder UI.

**C. Implementation tasks:**
1. Create features/research/ResearchTab.tsx
2. Show claims grouped by status with source links and excerpts
3. Add run button and live job status (polling until 12D)
4. Add confirm, reject and edit controls

**D. Dependencies:** 4F (Validation and uncertainty handling), 2D (Organization forms and profile shell)

**E. Expected output:** Working Research tab.

**F. Testing and verification:**
- Run research on a fixture organization and see claims
- Confirming a claim updates its badge

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Badges Sourced, Assumption, Confirmed visible
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 5 — Knowledge Base and RAG

*Goal:* Approved company knowledge, industry packs and retrieval.

#### 5A — Vector store and embeddings abstraction
**Complexity:** Medium · **Depends on:** 1B (Local infrastructure (Docker Compose)), 1I (Workspace tenancy foundation) · **Release:** MVP

**A. Objective:** Qdrant behind an interface with tenant filtering.

**B. Scope:** *Included:* Qdrant in compose (memory-limited), VectorStore and EmbeddingProvider interfaces, Qdrant adapter, one API embedding adapter, fake embeddings. *Excluded:* Ingestion, retrieval API.

**C. Implementation tasks:**
1. Add qdrant to infra/docker-compose.yml with mem_limit 768m
2. Create integrations/vector/base.py and qdrant.py
3. Create integrations/embeddings/base.py, fake.py and one API adapter
4. Require workspace_id in every upsert and search

**D. Dependencies:** 1B (Local infrastructure (Docker Compose)), 1I (Workspace tenancy foundation)

**E. Expected output:** Upsert and filtered search.

**F. Testing and verification:**
- Search in workspace A never returns workspace B vectors
- Fake embeddings make tests deterministic

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Collection naming documented
- [ ] Laptop memory check recorded
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 5B — Knowledge document ingestion
**Complexity:** Medium · **Depends on:** 5A (Vector store and embeddings abstraction), 1J (Background job runner) · **Release:** MVP

**A. Objective:** Upload, chunk and index company knowledge.

**B. Scope:** *Included:* knowledge_documents table, md and txt and text-PDF upload, heading-aware chunking, ingest job, reindex, delete, approval flag. *Excluded:* Retrieval API, UI.

**C. Implementation tasks:**
1. Create models/knowledge_document.py (type, status, version, approved_by, approved_at) with migration
2. Create services/chunking.py
3. Create jobs/ingest_document.py
4. Add upload, list, delete, reindex and approve endpoints
5. Only approved documents are searchable

**D. Dependencies:** 5A (Vector store and embeddings abstraction), 1J (Background job runner)

**E. Expected output:** Indexed knowledge.

**F. Testing and verification:**
- Unapproved document returns no chunks
- Deleting a document removes its vectors

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Chunk size configurable
- [ ] Re-ingest is idempotent
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 5C — Retrieval API
**Complexity:** Small · **Depends on:** 5B (Knowledge document ingestion) · **Release:** MVP

**A. Objective:** Grounded retrieval with an explicit "no answer" signal.

**B. Scope:** *Included:* retrieve(query, type, industry, k), score threshold, citations, answerable flag. *Excluded:* Response generation.

**C. Implementation tasks:**
1. Create services/retrieval.py
2. Return chunk text, document reference and score
3. Set answerable=false when no chunk passes the threshold
4. Add cross-tenant leak test

**D. Dependencies:** 5B (Knowledge document ingestion)

**E. Expected output:** Retrieval service.

**F. Testing and verification:**
- Known FAQ question returns the right chunk
- Off-topic question returns answerable=false

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Threshold tunable
- [ ] Leak test green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 5D — Knowledge UI
**Complexity:** Medium · **Depends on:** 5C (Retrieval API), 1E (Frontend skeleton and app shell) · **Release:** MVP

**A. Objective:** Manage and test knowledge from the dashboard.

**B. Scope:** *Included:* Agent Management, Knowledge page: upload, list, approve, reindex, query tester. *Excluded:* Agent configuration (14C).

**C. Implementation tasks:**
1. Create app/(dashboard)/agents/knowledge/page.tsx
2. Add upload and approve controls
3. Add a test-query box showing retrieved chunks and scores

**D. Dependencies:** 5C (Retrieval API), 1E (Frontend skeleton and app shell)

**E. Expected output:** Working knowledge page.

**F. Testing and verification:**
- Upload, approve, then query returns the chunk
- Unapprove removes it from results

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Status of indexing visible
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 5E — Industry packs and company knowledge seed
**Complexity:** Medium · **Depends on:** 5B (Knowledge document ingestion), 4E (Industry classification and context summary) · **Release:** MVP

**A. Objective:** Data-driven industry knowledge and the owner's company knowledge as editable files.

**B. Scope:** *Included:* Pack format and loader, packs for education, content creators (YouTube) and a generic fallback, company knowledge templates. *Excluded:* Hard-coding any industry into code.

**C. Implementation tasks:**
1. Create knowledge/packs/<industry>/pack.yaml (departments, common workflows, common pain points as hypotheses, terminology)
2. Create services/industry_packs.py and GET /industry-packs
3. Create knowledge/company/ templates (profile, services, pricing policy, security and privacy, FAQ, Institute OS capabilities, case studies) with TODO markers for the owner
4. Ingest company templates through 5B once filled

**D. Dependencies:** 5B (Knowledge document ingestion), 4E (Industry classification and context summary)

**E. Expected output:** Packs plus company templates.

**F. Testing and verification:**
- Loader rejects a malformed pack
- Packs are labelled hypotheses in the API

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Owner has filled at least services, pricing policy and FAQ
- [ ] New industry needs only a new folder
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 6 — AI Software Solution Builder

*Goal:* Workflows, inefficiencies, opportunities, blueprints, impact estimates and proposals, each stage separately testable.

#### 6A — Builder data models
**Complexity:** Medium · **Depends on:** 2A (Organization data models), 3E (Evidence and claim model) · **Release:** MVP

**A. Objective:** Tables and schemas for every builder artifact, versioned.

**B. Scope:** *Included:* organization_workflows, software_opportunities, software_blueprints, automation_workflows, solution_proposals. *Excluded:* Agents, API, UI.

**C. Implementation tasks:**
1. Create models for the five tables with workspace_id, version and status columns
2. Workflow status: hypothesized, confirmed, rejected
3. Opportunity status: suggested, accepted, rejected
4. Proposal status: draft, approved, sent, archived
5. Create matching Pydantic schemas in schemas/builder.py and one migration
6. Register organization_id handlers in the merge registry (2G)

**D. Dependencies:** 2A (Organization data models), 3E (Evidence and claim model)

**E. Expected output:** Builder schema in the database.

**F. Testing and verification:**
- Migration up and down
- Version increments create a new row, not an overwrite

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Merge registry test still green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6B — Workflow Discovery Agent
**Complexity:** Medium · **Depends on:** 6A (Builder data models), 4E (Industry classification and context summary), 5E (Industry packs and company knowledge seed), 3F (Agent test harness) · **Release:** MVP

**A. Objective:** Map departments and workflows from the organization profile and industry pack.

**B. Scope:** *Included:* Agent, prompt, schema, storage. *Excluded:* Inefficiency detection, UI.

**C. Implementation tasks:**
1. Create agents/builder/workflow_discovery.py and prompts/workflow_discovery/v1.md
2. Input: profile, claims and industry pack
3. Output: departments and workflows with steps, actors and tools
4. Tag each workflow hypothesized unless backed by a sourced claim reference
5. Add replay tests for the school and YouTube fixtures

**D. Dependencies:** 6A (Builder data models), 4E (Industry classification and context summary), 5E (Industry packs and company knowledge seed), 3F (Agent test harness)

**E. Expected output:** Stored workflows with evidence links.

**F. Testing and verification:**
- School fixture yields attendance, fees and admissions workflows tagged hypothesized
- The two fixtures produce clearly different workflows

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] No workflow is ever stored as confirmed by the agent
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6C — Workflow review API
**Complexity:** Small · **Depends on:** 6B (Workflow Discovery Agent) · **Release:** MVP

**A. Objective:** Let the owner confirm, reject or add workflows.

**B. Scope:** *Included:* List, patch, add manual, confirm with note. *Excluded:* UI.

**C. Implementation tasks:**
1. Create api/workflows.py
2. Confirm requires a note (who confirmed, how)
3. Manual workflows are tagged source=owner

**D. Dependencies:** 6B (Workflow Discovery Agent)

**E. Expected output:** Workflow review endpoints.

**F. Testing and verification:**
- Confirm without a note fails
- Rejected workflows are excluded from later stages

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 6D — Inefficiency Detection Agent
**Complexity:** Medium · **Depends on:** 6C (Workflow review API) · **Release:** MVP

**A. Objective:** Find repetitive, manual or bottleneck steps in workflows.

**B. Scope:** *Included:* Agent, evidence type, explicit frequency assumptions. *Excluded:* Solutions.

**C. Implementation tasks:**
1. Create agents/builder/inefficiency.py and prompts
2. Categories: manual repetition, bottleneck, communication gap, duplicate data entry
3. Each finding links to workflow steps and is marked hypothesis or sourced
4. Frequency and effort values appear as labelled assumptions

**D. Dependencies:** 6C (Workflow review API)

**E. Expected output:** Inefficiency list per organization.

**F. Testing and verification:**
- Findings for confirmed workflows are ranked above those from hypothesized ones
- No numeric claim lacks an assumption label

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Replay tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6E — Software Opportunity Generator
**Complexity:** Medium · **Depends on:** 6D (Inefficiency Detection Agent), 5C (Retrieval API) · **Release:** MVP

**A. Objective:** Generate several organization-specific automation opportunities.

**B. Scope:** *Included:* Agent using inefficiencies plus the company capabilities knowledge. *Excluded:* Scoring (6F), blueprints.

**C. Implementation tasks:**
1. Create agents/builder/opportunities.py and prompts
2. Retrieve what the company can actually build through 5C
3. Each opportunity states problem, proposed automation, business value in plain language and assumptions
4. Add a test that two different industries do not return the same opportunity set

**D. Dependencies:** 6D (Inefficiency Detection Agent), 5C (Retrieval API)

**E. Expected output:** Three or more opportunities where data allows.

**F. Testing and verification:**
- School fixture and YouTube fixture outputs differ materially
- Opportunity outside company capabilities is not produced

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Replay tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6F — Opportunity prioritization
**Complexity:** Small · **Depends on:** 6E (Software Opportunity Generator) · **Release:** MVP

**A. Objective:** Rank opportunities transparently.

**B. Scope:** *Included:* Deterministic scoring (impact, effort, confidence, fit), config weights, accept and reject API. *Excluded:* LLM scoring.

**C. Implementation tasks:**
1. Create services/opportunity_scoring.py
2. Store score components and rationale
3. Add accept, reject and reorder endpoints

**D. Dependencies:** 6E (Software Opportunity Generator)

**E. Expected output:** Ranked opportunities.

**F. Testing and verification:**
- Changing weights changes order predictably
- Scores reproducible for the same input

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Rationale shown in API output
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 6G — Software Solution Builder (blueprint)
**Complexity:** Medium · **Depends on:** 6F (Opportunity prioritization) · **Release:** MVP

**A. Objective:** Produce a customized software blueprint for accepted opportunities.

**B. Scope:** *Included:* Blueprint agent and schema. *Excluded:* Workflow comparison (6H), estimates (6I).

**C. Implementation tasks:**
1. Create agents/builder/blueprint.py and prompts
2. Schema: modules, key screens, data entities, user roles, integrations, automation triggers, delivery phases, risks, out-of-scope
3. Validate against the schema
4. Version every regeneration
5. Add replay tests

**D. Dependencies:** 6F (Opportunity prioritization)

**E. Expected output:** Versioned blueprint JSON.

**F. Testing and verification:**
- Blueprint covers only accepted opportunities
- Missing required section fails validation

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] If eval quality is poor, split into structure and detail passes before moving on
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6H — Automation workflow designer
**Complexity:** Medium · **Depends on:** 6G (Software Solution Builder (blueprint)) · **Release:** MVP

**A. Objective:** Show current versus proposed workflow per blueprint.

**B. Scope:** *Included:* Agent producing step-by-step comparison, triggers, human-in-the-loop points. *Excluded:* Cost.

**C. Implementation tasks:**
1. Create agents/builder/automation_design.py
2. Output: current steps, proposed steps, trigger, who approves
3. Store in automation_workflows
4. Add replay tests

**D. Dependencies:** 6G (Software Solution Builder (blueprint))

**E. Expected output:** Current-to-proposed workflow tables.

**F. Testing and verification:**
- Every proposed step maps to a current step or is marked new

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Human checkpoints present
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6I — Workload impact and cost estimator
**Complexity:** Medium · **Depends on:** 6H (Automation workflow designer), 5E (Industry packs and company knowledge seed) · **Release:** MVP

**A. Objective:** Honest, range-based estimates.

**B. Scope:** *Included:* Deterministic formulas, assumptions with low, base and high values, implementation effort from a rate card, owner-only price band. *Excluded:* Client-facing promises.

**C. Implementation tasks:**
1. Create services/impact_estimator.py
2. Inputs: task frequency, minutes per task, people count (confirmed or assumption)
3. Output hours saved per month as a range
4. Estimate build effort in person-days from blueprint modules and a rate card in config
5. Price band taken from the pricing-policy knowledge, visible only to the owner

**D. Dependencies:** 6H (Automation workflow designer), 5E (Industry packs and company knowledge seed)

**E. Expected output:** Estimates with ranges and assumption list.

**F. Testing and verification:**
- Same inputs give same outputs
- No single-point "guaranteed" figure is produced

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Formula documented in docs/ESTIMATION.md
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6J — Guardrail linter
**Complexity:** Medium · **Depends on:** 3E (Evidence and claim model), 3B (Structured output layer) · **Release:** MVP

**A. Objective:** Block unsafe or unsupported claims in client-facing text.

**B. Scope:** *Included:* Deterministic and LLM-judge checks for proposals and outreach. *Excluded:* Rewriting text.

**C. Implementation tasks:**
1. Create services/guardrails.py
2. Rules: guaranteed outcomes, employee-replacement claims, percentages without assumptions, unverified facts stated as fact, pressure language, missing required sections
3. Return violations with locations
4. Overrides need a logged owner reason

**D. Dependencies:** 3E (Evidence and claim model), 3B (Structured output layer)

**E. Expected output:** lint(text, context) service.

**F. Testing and verification:**
- Text with "guaranteed 90% savings" fails
- Clean fixture text passes
- Override is recorded

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Rule list documented
- [ ] Tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6K — Proposal Generator
**Complexity:** Medium · **Depends on:** 6I (Workload impact and cost estimator), 6J (Guardrail linter), 6H (Automation workflow designer) · **Release:** MVP

**A. Objective:** Client-friendly proposal and a one-page summary.

**B. Scope:** *Included:* Proposal agent, sections, versioning, lint run. *Excluded:* Export (6L), UI.

**C. Implementation tasks:**
1. Create agents/builder/proposal.py and prompts
2. Sections: summary, current workflow as understood, proposed workflow, benefits with ranges and assumptions, requirements, assumptions, next steps
3. Current workflow is worded as "to be confirmed" unless confirmed
4. Always run 6J and store results
5. Produce long and one-page versions

**D. Dependencies:** 6I (Workload impact and cost estimator), 6J (Guardrail linter), 6H (Automation workflow designer)

**E. Expected output:** Stored draft proposals.

**F. Testing and verification:**
- Unconfirmed workflow is never stated as fact
- Lint results saved with the proposal

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Replay tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6L — Proposal export
**Complexity:** Small · **Depends on:** 6K (Proposal Generator) · **Release:** MVP

**A. Objective:** HTML and PDF output of a proposal.

**B. Scope:** *Included:* Jinja template, branding from company knowledge, PDF rendering. *Excluded:* Sending.

**C. Implementation tasks:**
1. Create templates/proposal.html
2. Create services/proposal_export.py (HTML to PDF with headless Chromium)
3. Add GET /proposals/{id}/export?format=pdf

**D. Dependencies:** 6K (Proposal Generator)

**E. Expected output:** Downloadable proposal.

**F. Testing and verification:**
- PDF opens with all sections
- Hindi text renders correctly

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Fonts bundled
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 6M — Builder run API
**Complexity:** Medium · **Depends on:** 6K (Proposal Generator) · **Release:** MVP

**A. Objective:** Trigger and track each builder stage independently.

**B. Scope:** *Included:* Stage endpoints, jobs, stage status per organization. *Excluded:* LangGraph, UI.

**C. Implementation tasks:**
1. Create api/builder.py: POST /organizations/{id}/builder/{stage} for workflows, inefficiencies, opportunities, blueprint, automation, impact, proposal
2. Each stage is a job; a stage refuses to run if its prerequisite is missing
3. GET returns stage status and latest artifact

**D. Dependencies:** 6K (Proposal Generator)

**E. Expected output:** Stage-by-stage builder API.

**F. Testing and verification:**
- Running blueprint before opportunities is rejected
- Stage can be re-run, creating a new version

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] API tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6N — Builder UI
**Complexity:** Medium · **Depends on:** 6M (Builder run API), 4G (Research UI) · **Release:** MVP

**A. Objective:** Guide the owner through the builder.

**B. Scope:** *Included:* AI Software Builder page and Solutions tab with a stage stepper and review controls. *Excluded:* Proposal approval (6O).

**C. Implementation tasks:**
1. Create app/(dashboard)/builder/page.tsx and features/builder/Stepper.tsx
2. Show artifacts per stage with uncertainty badges
3. Allow confirm, reject, edit on workflows and accept on opportunities
4. Run and re-run buttons with job progress

**D. Dependencies:** 6M (Builder run API), 4G (Research UI)

**E. Expected output:** Working builder UI.

**F. Testing and verification:**
- Walk the school fixture through every stage in the browser
- Rejected workflow disappears from the next stage

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Each stage reviewable
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6O — Proposal UI and approval
**Complexity:** Medium · **Depends on:** 6N (Builder UI), 6L (Proposal export) · **Release:** MVP

**A. Objective:** Review, edit and approve proposals.

**B. Scope:** *Included:* Proposal viewer, editor, lint display, approve action, PDF download. *Excluded:* Sending.

**C. Implementation tasks:**
1. Create features/proposals/ProposalView.tsx
2. Show lint violations inline
3. Approve is blocked while violations exist unless overridden with a reason
4. Add PDF download

**D. Dependencies:** 6N (Builder UI), 6L (Proposal export)

**E. Expected output:** Approved proposal ready for outreach.

**F. Testing and verification:**
- Approval blocked with violations
- Override recorded
- PDF downloads

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Status transitions enforced by the API
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 6P — Builder evaluation suite
**Complexity:** Medium · **Depends on:** 6K (Proposal Generator), 3F (Agent test harness) · **Release:** MVP

**A. Objective:** Measure builder quality before relying on it.

**B. Scope:** *Included:* Eval cases for three fixtures, rubric, report. *Excluded:* Auto-tuning.

**C. Implementation tasks:**
1. Add backend/evals/builder_cases.py
2. Rubric: specificity, groundedness, absence of banned claims, differentiation between industries
3. Run with a real model once and record results in docs/EVAL_NOTES.md

**D. Dependencies:** 6K (Proposal Generator), 3F (Agent test harness)

**E. Expected output:** Baseline quality report.

**F. Testing and verification:**
- make eval produces a report
- Banned-claim rate is zero on the fixtures

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Weak areas listed as follow-up tasks
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 7 — Basic Leads and CRM

*Goal:* Lead pipeline with the 11 stages and a full activity timeline.

#### 7A — Lead models and stage rules
**Complexity:** Small · **Depends on:** 2A (Organization data models) · **Release:** MVP

**A. Objective:** Lead records with enforced stage transitions.

**B. Scope:** *Included:* leads, lead_activities, stage enum (11 stages), transition map. *Excluded:* API, UI.

**C. Implementation tasks:**
1. Create models/lead.py (organization_id, stage, owner_id, source, one active lead per organization) and lead_activity.py with migration
2. Create services/lead_stages.py with the allowed transition matrix
3. Rejected or Do not contact requires a reason
4. Register in merge registry

**D. Dependencies:** 2A (Organization data models)

**E. Expected output:** Lead tables and rules.

**F. Testing and verification:**
- Illegal transition raises an error
- Second active lead for the same organization is rejected

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Transition matrix documented
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 7B — Lead API and automatic stage hooks
**Complexity:** Medium · **Depends on:** 7A (Lead models and stage rules), 2B (Organization and contact API), 4D (Research pipeline) · **Release:** MVP

**A. Objective:** Manage leads and move them automatically where it is safe.

**B. Scope:** *Included:* Lead endpoints, timeline, event subscribers. *Excluded:* UI.

**C. Implementation tasks:**
1. Create api/leads.py
2. Subscribe to organization.created (create lead at Discovered) and research.completed (move to Researched)
3. Manual transitions validated by 7A
4. Every change writes a lead_activity

**D. Dependencies:** 7A (Lead models and stage rules), 2B (Organization and contact API), 4D (Research pipeline)

**E. Expected output:** Lead API and timeline.

**F. Testing and verification:**
- New organization gets a lead automatically
- Completed research advances the stage
- Timeline lists every change

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Backfill script for existing organizations
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 7C — Pipeline UI
**Complexity:** Medium · **Depends on:** 7B (Lead API and automatic stage hooks), 2D (Organization forms and profile shell) · **Release:** MVP

**A. Objective:** Kanban and table views of the pipeline.

**B. Scope:** *Included:* Leads and CRM page, stage move with validation errors, lead drawer, Lead tab. *Excluded:* Intervention queue.

**C. Implementation tasks:**
1. Create app/(dashboard)/leads/page.tsx with board and table toggle
2. Add the lead drawer with timeline
3. Fill the Lead tab on the organization profile

**D. Dependencies:** 7B (Lead API and automatic stage hooks), 2D (Organization forms and profile shell)

**E. Expected output:** Working CRM page.

**F. Testing and verification:**
- Move a card and see the activity entry
- Illegal move shows the server message

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Filters by stage and owner
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 8 — Outreach Foundation

*Goal:* Consent, communication data model, campaigns, message generation, approval and send policy.

#### 8A — Suppression and consent service
**Complexity:** Medium · **Depends on:** 2A (Organization data models), 1I (Workspace tenancy foundation) · **Release:** MVP

**A. Objective:** One authority on whether anyone may be contacted.

**B. Scope:** *Included:* suppression_records, normalization, can_contact(), consent fields, API. *Excluded:* Channel sending.

**C. Implementation tasks:**
1. Create models/suppression_record.py (channel or any, identifier type, normalized value, reason, source) with migration
2. Create services/consent.py with can_contact(org, contact, channel)
3. Organization-level do-not-contact blocks every channel
4. Add consent_basis and per-channel opt-in fields on contacts
5. Removing a suppression requires the owner and is logged

**D. Dependencies:** 2A (Organization data models), 1I (Workspace tenancy foundation)

**E. Expected output:** Central consent check.

**F. Testing and verification:**
- Suppressed email blocks that address and its organization-level rule
- Phone formats normalize to one value

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Used as the only gate in later subphases
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 8B — Communication data model
**Complexity:** Medium · **Depends on:** 2A (Organization data models), 7A (Lead models and stage rules) · **Release:** MVP

**A. Objective:** Unified conversation and message records.

**B. Scope:** *Included:* communication_channels, conversation_sessions, communication_logs. *Excluded:* Sending, providers.

**C. Implementation tasks:**
1. Create the three models with migration
2. communication_logs: direction, channel, provider_message_id (unique per channel), status, body, subject, error, timestamps
3. Sessions: organization, contact, lead, status, ai_paused, summary
4. Add GET /organizations/{id}/communications

**D. Dependencies:** 2A (Organization data models), 7A (Lead models and stage rules)

**E. Expected output:** Unified message store.

**F. Testing and verification:**
- Duplicate provider_message_id is rejected
- Timeline merges channels in time order

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Register in merge registry
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 8C — Campaign model and API
**Complexity:** Medium · **Depends on:** 8A (Suppression and consent service), 8B (Communication data model), 2B (Organization and contact API) · **Release:** MVP

**A. Objective:** Campaigns with eligibility-checked targets.

**B. Scope:** *Included:* campaigns, campaign_targets, target selection, eligibility pre-check. *Excluded:* UI, sending.

**C. Implementation tasks:**
1. Create models/campaign.py and campaign_target.py with migration
2. Campaign fields: channel, status, daily cap, schedule window, criteria
3. Target statuses: pending, drafted, approved, sent, replied, declined, skipped
4. Ineligible targets become skipped with a reason from 8A
5. Unique (campaign, organization)

**D. Dependencies:** 8A (Suppression and consent service), 8B (Communication data model), 2B (Organization and contact API)

**E. Expected output:** Campaign API.

**F. Testing and verification:**
- Suppressed organization is skipped with a reason
- Adding the same organization twice is rejected

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Merge registry updated
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 8D — Campaign UI
**Complexity:** Medium · **Depends on:** 8C (Campaign model and API), 2C (Organizations list UI) · **Release:** MVP

**A. Objective:** Create and monitor campaigns.

**B. Scope:** *Included:* Wizard, target picker, targets table, pause and resume, status counts. *Excluded:* Message approval UI (8F).

**C. Implementation tasks:**
1. Create app/(dashboard)/campaigns/ pages
2. Target picker reuses organization filters
3. Show skip reasons
4. Pause and resume controls

**D. Dependencies:** 8C (Campaign model and API), 2C (Organizations list UI)

**E. Expected output:** Working Campaigns page.

**F. Testing and verification:**
- Build a campaign from filters and see counts
- Paused campaign shows as paused

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Status shown on each target
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 8E — Outreach message agent
**Complexity:** Medium · **Depends on:** 6K (Proposal Generator), 6J (Guardrail linter), 5C (Retrieval API), 3F (Agent test harness) · **Release:** MVP

**A. Objective:** Personalized first-touch drafts that respect the facts.

**B. Scope:** *Included:* Agent for email and WhatsApp-length text, language option (English, Hindi), lint. *Excluded:* Sending, approval.

**C. Implementation tasks:**
1. Create agents/outreach/first_touch.py and prompts
2. Use only sourced or confirmed facts, otherwise phrase as a question
3. Include sender identity and an opt-out line
4. One concise question per message
5. Run lint 6J
6. Replay tests including a Hindi case

**D. Dependencies:** 6K (Proposal Generator), 6J (Guardrail linter), 5C (Retrieval API), 3F (Agent test harness)

**E. Expected output:** Draft generator.

**F. Testing and verification:**
- Draft never states a hypothesized workflow as fact
- Draft contains the opt-out line

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Length limits per channel enforced
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 8F — Draft approval workflow
**Complexity:** Medium · **Depends on:** 8E (Outreach message agent), 8C (Campaign model and API), 6J (Guardrail linter) · **Release:** MVP

**A. Objective:** Nothing is sent without owner approval in the MVP.

**B. Scope:** *Included:* message_drafts, edit, approve, reject, bulk approve, preview UI. *Excluded:* Sending.

**C. Implementation tasks:**
1. Create models/message_draft.py with migration (status: draft, pending_approval, approved, rejected, queued, sent; lint result; versions)
2. Add approval endpoints
3. Add draft preview and edit in the campaign targets table
4. Config flag REQUIRE_APPROVAL defaults to true

**D. Dependencies:** 8E (Outreach message agent), 8C (Campaign model and API), 6J (Guardrail linter)

**E. Expected output:** Approved drafts ready to queue.

**F. Testing and verification:**
- Unapproved draft cannot be queued
- Editing an approved draft returns it to pending

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Approver recorded
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 8G — Send policy engine
**Complexity:** Medium · **Depends on:** 8F (Draft approval workflow), 8A (Suppression and consent service), 8B (Communication data model) · **Release:** MVP

**A. Objective:** A single place that decides whether a message may go out.

**B. Scope:** *Included:* evaluate_send and dispatch_message entry point, frequency limits, quiet hours, caps, decision log. *Excluded:* Real providers.

**C. Implementation tasks:**
1. Create services/send_policy.py
2. Checks: suppression, approved draft, one first touch per organization per N days across channels, maximum follow-ups, no send after decline, daily cap, quiet hours (IST), conversation ai_paused, sender health hook
3. Create services/dispatch.py as the only path to providers
4. Log every allow and deny with a reason

**D. Dependencies:** 8F (Draft approval workflow), 8A (Suppression and consent service), 8B (Communication data model)

**E. Expected output:** Policy gate.

**F. Testing and verification:**
- Each rule has a failing and a passing test
- Direct provider calls outside dispatch fail a code-search test

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Rules configurable in settings
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 9 — Email Channel

*Goal:* Sending, validation, unsubscribe, bounces, authentication and inbound replies.

#### 9A — Email provider abstraction and dev sink
**Complexity:** Medium · **Depends on:** 8G (Send policy engine), 1J (Background job runner), 1B (Local infrastructure (Docker Compose)) · **Release:** MVP

**A. Objective:** Send email safely in development.

**B. Scope:** *Included:* EmailProvider interface, SMTP adapter to Mailpit, fake provider, send job, recipient allow-list guard. *Excluded:* Production provider.

**C. Implementation tasks:**
1. Create integrations/email/base.py, smtp.py, fake.py
2. Create jobs/send_email.py with idempotency key
3. Add the dispatch email branch rendering plain and HTML
4. Add Message-ID and threading headers
5. Add ALLOWED_RECIPIENTS guard that blocks non-listed addresses outside production

**D. Dependencies:** 8G (Send policy engine), 1J (Background job runner), 1B (Local infrastructure (Docker Compose))

**E. Expected output:** Email visible in Mailpit.

**F. Testing and verification:**
- Approved draft appears in Mailpit
- Recipient outside the allow-list is blocked in dev
- Retrying a job does not send twice

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Communication log written per send
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 9B — Production email adapter
**Complexity:** Medium · **Depends on:** 9A (Email provider abstraction and dev sink) · **Release:** MVP

**A. Objective:** One real provider behind the interface.

**B. Scope:** *Included:* Adapter for the chosen provider (SES, Postmark or Resend), env config, rate limiter. *Excluded:* DNS setup (9F).

**C. Implementation tasks:**
1. Create integrations/email/<provider>.py
2. Implement send and event parsing
3. Add per-second send limiter
4. Test with owned inboxes only

**D. Dependencies:** 9A (Email provider abstraction and dev sink)

**E. Expected output:** Real email sent to test addresses.

**F. Testing and verification:**
- Message arrives in a test Gmail and an Outlook inbox
- Provider message id stored

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Provider account steps in docs/EMAIL_SETUP.md
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 9C — Email address validation
**Complexity:** Small · **Depends on:** 2B (Organization and contact API) · **Release:** MVP

**A. Objective:** Avoid sending to bad addresses.

**B. Scope:** *Included:* Syntax, disposable domains, MX lookup with cache, role-account flag. *Excluded:* Paid verification API.

**C. Implementation tasks:**
1. Create services/email_validation.py (email-validator, dnspython)
2. Store result in contact email_validity
3. Invalid addresses are not sendable in 8G

**D. Dependencies:** 2B (Organization and contact API)

**E. Expected output:** Validity status per contact.

**F. Testing and verification:**
- Malformed address and domain without MX fail
- Valid address passes

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Cache TTL set
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 9D — Unsubscribe flow
**Complexity:** Medium · **Depends on:** 9A (Email provider abstraction and dev sink), 8A (Suppression and consent service) · **Release:** MVP

**A. Objective:** One-click opt-out that actually stops outreach.

**B. Scope:** *Included:* Signed token, public page, List-Unsubscribe headers, footer, suppression. *Excluded:* Preference center.

**C. Implementation tasks:**
1. Create services/unsubscribe.py (signed token) and api/public_unsubscribe.py
2. Add List-Unsubscribe and List-Unsubscribe-Post headers
3. Footer with sender identity and address from settings
4. Unsubscribe adds suppression, moves lead to Do not contact, cancels queued drafts

**D. Dependencies:** 9A (Email provider abstraction and dev sink), 8A (Suppression and consent service)

**E. Expected output:** Working unsubscribe link.

**F. Testing and verification:**
- Click link then address is suppressed and queued mail is cancelled
- Tampered token is rejected

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Works without login
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 9E — Bounce and complaint handling
**Complexity:** Medium · **Depends on:** 9B (Production email adapter), 8A (Suppression and consent service) · **Release:** MVP

**A. Objective:** Learn from bounces and complaints automatically.

**B. Scope:** *Included:* Webhook with signature check, hard and soft bounce rules, complaint rules. *Excluded:* Metrics (9H).

**C. Implementation tasks:**
1. Create api/webhooks/email.py
2. Hard bounce: suppress and mark address invalid
3. Soft bounce: count, suppress after N
4. Complaint: suppress contact and flag campaign
5. Update communication log status
6. Make processing idempotent

**D. Dependencies:** 9B (Production email adapter), 8A (Suppression and consent service)

**E. Expected output:** Delivery events applied.

**F. Testing and verification:**
- Replayed webhook is applied once
- Hard bounce blocks further sends

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Signature failures rejected
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 9F — Email authentication checker and guide
**Complexity:** Small · **Depends on:** 9B (Production email adapter) · **Release:** MVP

**A. Objective:** Prove SPF, DKIM and DMARC are in place before real campaigns.

**B. Scope:** *Included:* DNS checker, setup guide, warm-up plan, Settings status endpoint. *Excluded:* Changing DNS for you.

**C. Implementation tasks:**
1. Write docs/EMAIL_SETUP.md (use a sending subdomain, SPF, DKIM, DMARC, warm-up schedule)
2. Create services/dns_check.py
3. Add GET /settings/email-auth

**D. Dependencies:** 9B (Production email adapter)

**E. Expected output:** Status for the sending domain.

**F. Testing and verification:**
- Checker reports missing and present records for a test domain

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Guide followed once for the owner's domain
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 9G — Inbound email ingestion
**Complexity:** Medium · **Depends on:** 9A (Email provider abstraction and dev sink), 8B (Communication data model) · **Release:** MVP

**A. Objective:** Capture replies into conversations.

**B. Scope:** *Included:* Provider inbound webhook or IMAP poller, reply parsing, thread matching, unmatched queue, auto-reply flags. *Excluded:* Classification.

**C. Implementation tasks:**
1. Create jobs/ingest_email.py
2. Strip quoted text
3. Match by In-Reply-To, References or plus-address
4. Unmatched messages go to an unmatched list
5. Detect Auto-Submitted and out-of-office headers
6. Emit message.received

**D. Dependencies:** 9A (Email provider abstraction and dev sink), 8B (Communication data model)

**E. Expected output:** Replies appear in communication logs.

**F. Testing and verification:**
- Reply sent to Mailpit-routed address attaches to the right session
- Unknown sender lands in unmatched

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Event emitted for each message
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 9H — Deliverability metrics and health gate
**Complexity:** Medium · **Depends on:** 9E (Bounce and complaint handling), 8G (Send policy engine) · **Release:** MVP

**A. Objective:** Pause sending automatically when reputation is at risk.

**B. Scope:** *Included:* Daily rates, thresholds, auto-pause, warm-up cap ramp. *Excluded:* Analytics UI.

**C. Implementation tasks:**
1. Create services/deliverability.py
2. Compute sent, delivered, bounced, complained per sending domain per day
3. Add thresholds in config
4. Policy engine reads health and pauses campaigns
5. Add GET /deliverability

**D. Dependencies:** 9E (Bounce and complaint handling), 8G (Send policy engine)

**E. Expected output:** Health status and auto-pause.

**F. Testing and verification:**
- Simulated 6 percent bounce rate pauses sending
- Warm-up cap limits day-one volume

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Pause reason visible in the campaign
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 10 — WhatsApp Channel

*Goal:* Official WhatsApp Business Platform with permission-aware sending.

#### 10A — WhatsApp provider abstraction and webhook
**Complexity:** Medium · **Depends on:** 8B (Communication data model), 1C (Backend skeleton (FastAPI)) · **Release:** MVP

**A. Objective:** Receive and verify WhatsApp events.

**B. Scope:** *Included:* Interface, fake provider, Meta Cloud API adapter skeleton, webhook verification and signature check, setup guide. *Excluded:* Sending logic.

**C. Implementation tasks:**
1. Create integrations/whatsapp/base.py, fake.py, meta_cloud.py
2. Add api/webhooks/whatsapp.py with GET verify and POST signature check
3. Write docs/WHATSAPP_SETUP.md (business verification, number, access token, templates, tunnel for local testing)

**D. Dependencies:** 8B (Communication data model), 1C (Backend skeleton (FastAPI))

**E. Expected output:** Verified webhook endpoint.

**F. Testing and verification:**
- Meta test webhook verifies through a tunnel
- Bad signature returns 403

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Secrets only in env
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 10B — WhatsApp templates
**Complexity:** Medium · **Depends on:** 10A (WhatsApp provider abstraction and webhook) · **Release:** MVP

**A. Objective:** Manage Meta-approved templates.

**B. Scope:** *Included:* whatsapp_templates, sync, submit, variable mapping. *Excluded:* Sending.

**C. Implementation tasks:**
1. Create models/whatsapp_template.py with migration
2. Add sync job and submission call
3. Map message drafts to template plus variables

**D. Dependencies:** 10A (WhatsApp provider abstraction and webhook)

**E. Expected output:** Template catalog with status.

**F. Testing and verification:**
- Fake provider approves a template
- Draft maps to a template with variables filled

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Per-template cost note recorded
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 10C — WhatsApp outbound with permission gating
**Complexity:** Medium · **Depends on:** 10B (WhatsApp templates), 8G (Send policy engine), 8A (Suppression and consent service) · **Release:** MVP

**A. Objective:** Send only where the rules allow, and create manual tasks otherwise.

**B. Scope:** *Included:* Dispatch branch, opt-in check, 24-hour service window, human-assisted task. *Excluded:* Inbound handling.

**C. Implementation tasks:**
1. Extend services/dispatch.py for WhatsApp
2. Business-initiated message requires an approved template and recorded opt-in
3. Without opt-in create a human-assisted task with draft text and a click-to-chat link
4. Free-form only inside the service window
5. Update statuses from delivery webhooks

**D. Dependencies:** 10B (WhatsApp templates), 8G (Send policy engine), 8A (Suppression and consent service)

**E. Expected output:** Compliant WhatsApp sending.

**F. Testing and verification:**
- No opt-in produces a task, not a send
- Opted-in contact receives a template through the fake provider

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Decision logged per attempt
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 10D — WhatsApp inbound and opt-out
**Complexity:** Medium · **Depends on:** 10C (WhatsApp outbound with permission gating) · **Release:** MVP

**A. Objective:** Capture replies and honor stop requests.

**B. Scope:** *Included:* Inbound processing, phone matching, window tracking, STOP keywords (English, Hindi), suppression. *Excluded:* Classification.

**C. Implementation tasks:**
1. Extend api/webhooks/whatsapp.py
2. Match by normalized phone
3. Update last_inbound_at on the session
4. Keyword list for stop requests adds suppression
5. Emit message.received

**D. Dependencies:** 10C (WhatsApp outbound with permission gating)

**E. Expected output:** Inbound WhatsApp stored and stop requests honored.

**F. Testing and verification:**
- "STOP" suppresses the number
- Inbound opens the 24-hour window

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Media stored as type only
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 11 — Conversation Intelligence

*Goal:* Understand replies, remember context, draft grounded answers.

#### 11A — Threading and identity resolution
**Complexity:** Medium · **Depends on:** 9G (Inbound email ingestion), 10D (WhatsApp inbound and opt-out) · **Release:** MVP

**A. Objective:** Every inbound message lands on the right contact, organization and conversation.

**B. Scope:** *Included:* Resolver, unified timeline query, unmatched queue handling. *Excluded:* Classification.

**C. Implementation tasks:**
1. Create services/identity_resolution.py
2. Map email or phone to contact, organization and session
3. Create a session when a known contact writes first
4. Same contact on two channels shares one timeline
5. Subscribe to message.received

**D. Dependencies:** 9G (Inbound email ingestion), 10D (WhatsApp inbound and opt-out)

**E. Expected output:** Resolved inbound messages.

**F. Testing and verification:**
- Email and WhatsApp from one contact appear in one timeline
- Unknown sender is queued, not guessed

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Resolver covered by tests
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 11B — Response classification agent
**Complexity:** Medium · **Depends on:** 3F (Agent test harness), 11A (Threading and identity resolution) · **Release:** MVP

**A. Objective:** Label each inbound message reliably.

**B. Scope:** *Included:* Classifier, labeled eval set, confidence and evidence span. *Excluded:* Taking actions.

**C. Implementation tasks:**
1. Create agents/conversation/classify.py and prompts
2. Labels: interested, not_interested, question, pricing_request, demo_request, custom_dev_request, complaint, opt_out, out_of_office, wrong_contact, auto_reply, other
3. Handle English, Hindi and mixed text
4. Create at least 60 labeled messages in tests/fixtures/messages.jsonl
5. Low confidence maps to question or human review

**D. Dependencies:** 3F (Agent test harness), 11A (Threading and identity resolution)

**E. Expected output:** Classification with confidence.

**F. Testing and verification:**
- Eval accuracy on the fixture set recorded in docs/EVAL_NOTES.md
- Opt-out and complaint recall reviewed manually

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Target thresholds written down
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 11C — Opt-out and decline handler
**Complexity:** Small · **Depends on:** 11B (Response classification agent), 8A (Suppression and consent service), 7B (Lead API and automatic stage hooks) · **Release:** MVP

**A. Objective:** Stop outreach immediately and correctly.

**B. Scope:** *Included:* Rules plus classifier outcomes, suppression, lead stage, cancel queued drafts. *Excluded:* Replies.

**C. Implementation tasks:**
1. Create services/decline_handler.py
2. opt_out suppresses all channels for the contact
3. not_interested stops the organization's sequence and moves the lead to Rejected
4. Ambiguous cases pause the sequence and flag a human
5. Cancel queued and pending drafts

**D. Dependencies:** 11B (Response classification agent), 8A (Suppression and consent service), 7B (Lead API and automatic stage hooks)

**E. Expected output:** Reliable stop behavior.

**F. Testing and verification:**
- "Please remove us" suppresses
- "Not now" stops follow-ups without permanent suppression

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Each path logged
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 11D — Conversation memory
**Complexity:** Medium · **Depends on:** 11A (Threading and identity resolution), 3D (Agent execution logging and budgets) · **Release:** MVP

**A. Objective:** Compact, accurate context for each conversation.

**B. Scope:** *Included:* Rolling summary, extracted facts, context assembler with token budget. *Excluded:* Cross-client memory (18G).

**C. Implementation tasks:**
1. Create services/conversation_memory.py
2. Summarize after N messages and store in the session
3. Extract requirements, objections and contact preferences
4. Build the prompt context: organization, proposal summary, session summary, last K messages, retrieved knowledge

**D. Dependencies:** 11A (Threading and identity resolution), 3D (Agent execution logging and budgets)

**E. Expected output:** Context builder.

**F. Testing and verification:**
- Long fixture conversation fits the token budget
- Summary keeps stated requirements

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Budget configurable
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 11E — Response generation agent
**Complexity:** Medium · **Depends on:** 11D (Conversation memory), 5C (Retrieval API), 8F (Draft approval workflow), 6J (Guardrail linter) · **Release:** MVP

**A. Objective:** Draft grounded replies, never guess.

**B. Scope:** *Included:* Agent, autonomy setting (draft_only default), lint, approval. *Excluded:* Auto-send.

**C. Implementation tasks:**
1. Create agents/conversation/respond.py and prompts
2. Answer only from approved knowledge and the proposal
3. If not answerable, or the topic is pricing, negotiation or custom development, create a handover flag instead of an answer
4. Disclose being an AI when asked
5. Drafts go through 8F

**D. Dependencies:** 11D (Conversation memory), 5C (Retrieval API), 8F (Draft approval workflow), 6J (Guardrail linter)

**E. Expected output:** Reply drafts.

**F. Testing and verification:**
- Pricing question yields a handover flag
- FAQ question yields a cited draft

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] No send without approval in the MVP
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 11F — Objection handling pack
**Complexity:** Small · **Depends on:** 5E (Industry packs and company knowledge seed), 11B (Response classification agent) · **Release:** MVP

**A. Objective:** Approved responses to common objections.

**B. Scope:** *Included:* Objection library, retrieval filter, one-attempt rule. *Excluded:* Persuasion tactics.

**C. Implementation tasks:**
1. Create knowledge/company/objections.md (owner-written)
2. Tag objection types in the classifier output
3. Respond once, then ask permission to follow up or close

**D. Dependencies:** 5E (Industry packs and company knowledge seed), 11B (Response classification agent)

**E. Expected output:** Objection responses.

**F. Testing and verification:**
- "Too expensive" retrieves the approved response
- A second objection does not trigger another rebuttal

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Owner approved the library
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 11G — Unified communications UI
**Complexity:** Medium · **Depends on:** 11E (Response generation agent), 8F (Draft approval workflow), 11A (Threading and identity resolution), 1E (Frontend skeleton and app shell) · **Release:** MVP

**A. Objective:** One inbox for every channel.

**B. Scope:** *Included:* Inbox, conversation view, draft approval, AI pause toggle, organization tab. *Excluded:* Intervention queue.

**C. Implementation tasks:**
1. Create app/(dashboard)/communications/ pages
2. Filters by channel, status, needs attention
3. Timeline with status badges
4. Draft cards with edit, approve, send
5. Pause AI control

**D. Dependencies:** 11E (Response generation agent), 8F (Draft approval workflow), 11A (Threading and identity resolution), 1E (Frontend skeleton and app shell)

**E. Expected output:** Working Communications page.

**F. Testing and verification:**
- Simulated inbound shows in the inbox
- Approving a draft sends through dispatch

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Message status visible
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 12 — Human Intervention

*Goal:* Escalation, handover packets, notifications, realtime updates, demos.

#### 12A — Lead qualification agent
**Complexity:** Medium · **Depends on:** 11B (Response classification agent), 7B (Lead API and automatic stage hooks) · **Release:** MVP

**A. Objective:** Decide when the owner must step in.

**B. Scope:** *Included:* Trigger rules plus LLM check, urgency, recommended action, stage update. *Excluded:* Notifications.

**C. Implementation tasks:**
1. Create agents/conversation/qualify.py and services/escalation_rules.py
2. Triggers: interest, demo request, pricing or negotiation, custom development, question beyond authority, complaint, in-person meeting request
3. Bias toward escalating
4. Move the lead to Interested or Human intervention required

**D. Dependencies:** 11B (Response classification agent), 7B (Lead API and automatic stage hooks)

**E. Expected output:** Qualification results.

**F. Testing and verification:**
- Each trigger has a fixture message that escalates
- Ordinary auto-reply does not

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] False-negative review noted
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 12B — Intervention and notification models
**Complexity:** Medium · **Depends on:** 12A (Lead qualification agent), 1I (Workspace tenancy foundation) · **Release:** MVP

**A. Objective:** Store escalations and notifications.

**B. Scope:** *Included:* human_interventions, notifications, API, idempotent creation. *Excluded:* Delivery.

**C. Implementation tasks:**
1. Create the two models with migration
2. Status: open, acknowledged, in_progress, resolved, dismissed
3. One open intervention per (session, reason)
4. Add list, read, acknowledge, resolve endpoints

**D. Dependencies:** 12A (Lead qualification agent), 1I (Workspace tenancy foundation)

**E. Expected output:** Intervention and notification API.

**F. Testing and verification:**
- Same trigger twice yields one open intervention
- Notifications are per-user

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Merge registry updated
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 12C — Handover packet generator
**Complexity:** Medium · **Depends on:** 12B (Intervention and notification models), 11D (Conversation memory), 6K (Proposal Generator) · **Release:** MVP

**A. Objective:** Give the owner everything needed in one view.

**B. Scope:** *Included:* Human Handover Agent, deterministic assembly, versioned packet. *Excluded:* UI.

**C. Implementation tasks:**
1. Create agents/conversation/handover.py
2. Packet: organization and contacts, summary, transcript link, requirements, proposed solution, objections, claims to confirm, recommended next action
3. Assemble facts deterministically and let the LLM write only summaries

**D. Dependencies:** 12B (Intervention and notification models), 11D (Conversation memory), 6K (Proposal Generator)

**E. Expected output:** Stored packets.

**F. Testing and verification:**
- Packet includes every README handover field
- Transcript link opens the full thread

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Packet regenerates on new messages
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 12D — Realtime infrastructure
**Complexity:** Medium · **Depends on:** 1H (Authentication frontend), 1J (Background job runner) · **Release:** MVP

**A. Objective:** Push events to the browser.

**B. Scope:** *Included:* Authenticated WebSocket, Redis pub/sub per workspace, client hook, polling fallback. *Excluded:* Specific screens.

**C. Implementation tasks:**
1. Create api/ws.py and services/realtime.py
2. Event types: notification.created, job.updated, agent_execution.updated, message.received
3. Create frontend/src/lib/realtime.ts with reconnect and backoff

**D. Dependencies:** 1H (Authentication frontend), 1J (Background job runner)

**E. Expected output:** Realtime channel.

**F. Testing and verification:**
- Job status change reaches an open page
- Other workspace receives nothing

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Auth required
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 12E — Notification delivery
**Complexity:** Medium · **Depends on:** 12B (Intervention and notification models), 12D (Realtime infrastructure), 9A (Email provider abstraction and dev sink) · **Release:** MVP

**A. Objective:** Reach the owner reliably.

**B. Scope:** *Included:* In-app and owner email, preferences, quiet hours, digest. *Excluded:* Telegram or WhatsApp-to-owner.

**C. Implementation tasks:**
1. Create services/notify.py
2. Deliver in-app through 12D and email to the owner address
3. Owner emails bypass prospect suppression
4. Add notification preferences endpoint

**D. Dependencies:** 12B (Intervention and notification models), 12D (Realtime infrastructure), 9A (Email provider abstraction and dev sink)

**E. Expected output:** Owner alerted on escalation.

**F. Testing and verification:**
- Interested reply produces an in-app item and an email in Mailpit
- Quiet hours defer low urgency

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Preferences stored
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 12F — Intervention UI and AI pause
**Complexity:** Medium · **Depends on:** 12C (Handover packet generator), 12E (Notification delivery), 11G (Unified communications UI) · **Release:** MVP

**A. Objective:** Handle escalations from one queue.

**B. Scope:** *Included:* Queue, packet viewer, acknowledge, take over, resolve, notification bell. *Excluded:* Demo scheduling.

**C. Implementation tasks:**
1. Create app/(dashboard)/intervention/ pages
2. Take over sets ai_paused so 8G blocks automated sends
3. Human replies go through dispatch
4. Resolve records the outcome and updates the lead

**D. Dependencies:** 12C (Handover packet generator), 12E (Notification delivery), 11G (Unified communications UI)

**E. Expected output:** Working Human Intervention page.

**F. Testing and verification:**
- Take over blocks AI drafts from sending
- Resolve changes the lead stage

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Bell shows unread count
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 12G — Demo scheduling
**Complexity:** Small · **Depends on:** 12F (Intervention UI and AI pause), 7B (Lead API and automatic stage hooks) · **Release:** MVP

**A. Objective:** Record and communicate demos.

**B. Scope:** *Included:* demos table, owner entry, proposed-time draft, ICS file, reminder. *Excluded:* Calendar integrations.

**C. Implementation tasks:**
1. Create models/demo.py with migration
2. Add API and a small form in the lead drawer
3. Generate an ICS file
4. Move lead to Demo scheduled

**D. Dependencies:** 12F (Intervention UI and AI pause), 7B (Lead API and automatic stage hooks)

**E. Expected output:** Demo records.

**F. Testing and verification:**
- Scheduling a demo changes the stage and creates a reminder

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] ICS opens in a calendar app
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

### Phase 13 — LangGraph Orchestration

*Goal:* Wrap tested agents into resumable graphs with human gates.

#### 13A — LangGraph foundation
**Complexity:** Medium · **Depends on:** 3D (Agent execution logging and budgets), 1J (Background job runner) · **Release:** MVP

**A. Objective:** Prove graphs, checkpoints and human interrupts work in this codebase.

**B. Scope:** *Included:* Dependency, state schema, Postgres checkpointer, trivial graph. *Excluded:* Real agents.

**C. Implementation tasks:**
1. Add langgraph and the Postgres checkpointer
2. Create graphs/state.py (ids and statuses, not large payloads)
3. Create a two-node test graph with an interrupt and resume
4. Use thread_id per run

**D. Dependencies:** 3D (Agent execution logging and budgets), 1J (Background job runner)

**E. Expected output:** Working test graph.

**F. Testing and verification:**
- Graph pauses at the interrupt and resumes after restart of the worker

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Pattern documented
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 13B — Research subgraph
**Complexity:** Small · **Depends on:** 13A (LangGraph foundation), 4F (Validation and uncertainty handling) · **Release:** MVP

**A. Objective:** Orchestrate research without duplicating logic.

**B. Scope:** *Included:* Nodes calling existing services, conditional edges, retries. *Excluded:* Builder.

**C. Implementation tasks:**
1. Create graphs/research.py
2. Nodes: research, classify, validate
3. Insufficient data routes to a human-review state

**D. Dependencies:** 13A (LangGraph foundation), 4F (Validation and uncertainty handling)

**E. Expected output:** Research graph.

**F. Testing and verification:**
- Fixture organization runs through; thin data pauses for review

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Nodes only call service functions
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 13C — Builder subgraph
**Complexity:** Medium · **Depends on:** 13A (LangGraph foundation), 6K (Proposal Generator) · **Release:** MVP

**A. Objective:** Chain the builder stages with review gates.

**B. Scope:** *Included:* Graph, interrupts after workflows, opportunities and proposal. *Excluded:* Outreach.

**C. Implementation tasks:**
1. Create graphs/builder.py
2. Interrupts wait for owner confirm or accept
3. Resume continues with the accepted set
4. Per-node retry

**D. Dependencies:** 13A (LangGraph foundation), 6K (Proposal Generator)

**E. Expected output:** Builder graph.

**F. Testing and verification:**
- Graph stops at each gate and continues after approval
- Rejected workflow is excluded downstream

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Failure at one node is resumable
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 13D — Conversation subgraph
**Complexity:** Medium · **Depends on:** 13A (LangGraph foundation), 12C (Handover packet generator), 11E (Response generation agent), 11C (Opt-out and decline handler) · **Release:** MVP

**A. Objective:** Route each inbound message correctly.

**B. Scope:** *Included:* Graph from message.received through classification and branches. *Excluded:* Outbound sequencing.

**C. Implementation tasks:**
1. Create graphs/conversation.py
2. Branches: opt_out to suppression, not_interested to stop, interested or escalating to qualify and handover, question to draft reply
3. Subscribe via the event dispatcher

**D. Dependencies:** 13A (LangGraph foundation), 12C (Handover packet generator), 11E (Response generation agent), 11C (Opt-out and decline handler)

**E. Expected output:** Conversation graph.

**F. Testing and verification:**
- Each fixture class takes the expected branch end to end

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Branch table documented
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 13E — Top-level pipeline and controls
**Complexity:** Medium · **Depends on:** 13B (Research subgraph), 13C (Builder subgraph), 13D (Conversation subgraph), 8G (Send policy engine) · **Release:** MVP

**A. Objective:** Run the whole organization pipeline with safe controls.

**B. Scope:** *Included:* Composed graph, stage gating, budget checks, pause, resume, cancel, concurrency limit. *Excluded:* UI.

**C. Implementation tasks:**
1. Create graphs/pipeline.py and api/pipeline.py
2. Require approved drafts before any send
3. Enforce budget from 3D
4. Limit concurrent runs to 1 or 2
5. Record run history

**D. Dependencies:** 13B (Research subgraph), 13C (Builder subgraph), 13D (Conversation subgraph), 8G (Send policy engine)

**E. Expected output:** Pipeline API.

**F. Testing and verification:**
- Cancel stops a run at the next node
- Budget exceeded halts with a clear status

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Idempotent restarts
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 13F — Agent execution monitor UI
**Complexity:** Medium · **Depends on:** 13E (Top-level pipeline and controls), 12D (Realtime infrastructure) · **Release:** MVP

**A. Objective:** See what agents are doing.

**B. Scope:** *Included:* Executions page, run progress, cost and errors, retry and cancel. *Excluded:* Agent configuration.

**C. Implementation tasks:**
1. Create app/(dashboard)/agents/executions/page.tsx
2. Show node progress through realtime
3. Drill-down with redacted inputs and outputs
4. Retry and cancel buttons

**D. Dependencies:** 13E (Top-level pipeline and controls), 12D (Realtime infrastructure)

**E. Expected output:** Working monitor.

**F. Testing and verification:**
- Live run updates without refresh
- Failed node can be retried

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Costs shown per run
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 14 — MVP Integration and Release

*Goal:* Dashboard, settings, agent control, end-to-end tests, security smoke and a pilot.

#### 14A — Overview dashboard
**Complexity:** Medium · **Depends on:** 7B (Lead API and automatic stage hooks), 9H (Deliverability metrics and health gate), 12B (Intervention and notification models) · **Release:** MVP

**A. Objective:** Show MVP metrics.

**B. Scope:** *Included:* Metrics API and cards for available data. *Excluded:* Advanced analytics (19).

**C. Implementation tasks:**
1. Create api/overview.py
2. Metrics: organizations discovered, researched, contacted, delivery and bounce rates, replies, interested, demos
3. Build cards and simple charts on the Overview page

**D. Dependencies:** 7B (Lead API and automatic stage hooks), 9H (Deliverability metrics and health gate), 12B (Intervention and notification models)

**E. Expected output:** Working dashboard.

**F. Testing and verification:**
- Numbers match database queries on seeded data

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Empty states handled
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 14B — Settings and integrations page
**Complexity:** Medium · **Depends on:** 9F (Email authentication checker and guide), 10A (WhatsApp provider abstraction and webhook), 12E (Notification delivery) · **Release:** MVP

**A. Objective:** See and test every integration without exposing keys.

**B. Scope:** *Included:* Status per integration, test buttons, sender identity, policy settings. *Excluded:* RBAC.

**C. Implementation tasks:**
1. Create app/(dashboard)/settings/page.tsx and api/settings.py
2. Show configured and last-test status, never values
3. Add test email to the owner
4. Edit caps, quiet hours, autonomy level

**D. Dependencies:** 9F (Email authentication checker and guide), 10A (WhatsApp provider abstraction and webhook), 12E (Notification delivery)

**E. Expected output:** Settings page.

**F. Testing and verification:**
- API responses never include secrets
- Test email arrives in Mailpit

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Policy edits apply to 8G
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 14C — Agent management
**Complexity:** Medium · **Depends on:** 3D (Agent execution logging and budgets), 5D (Knowledge UI), 3C (Prompt registry) · **Release:** MVP

**A. Objective:** Control agents without code changes.

**B. Scope:** *Included:* agent_configurations table, API, UI listing all 13 agents. *Excluded:* Prompt editing.

**C. Implementation tasks:**
1. Create models/agent_configuration.py with migration
2. Fields: enabled, model tier, prompt version, temperature, autonomy level
3. Make tracking and prompt loading read configuration
4. Build the Agent Management page; unbuilt agents show as not available

**D. Dependencies:** 3D (Agent execution logging and budgets), 5D (Knowledge UI), 3C (Prompt registry)

**E. Expected output:** Configurable agents.

**F. Testing and verification:**
- Disabling an agent stops its jobs with a clear error
- Changing the model tier takes effect on the next run

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Defaults seeded
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 14D — Backend end-to-end test
**Complexity:** Medium · **Depends on:** 13E (Top-level pipeline and controls), 12F (Intervention UI and AI pause) · **Release:** MVP

**A. Objective:** One automated scenario covering the MVP success criteria.

**B. Scope:** *Included:* Test with fake LLM and providers, Mailpit. *Excluded:* UI.

**C. Implementation tasks:**
1. Create backend/tests/e2e/test_mvp_flow.py
2. Steps: add organization, research from fixtures, builder, approved proposal, campaign, approve, send, simulated reply, classification, handover, notification
3. Assert lead timeline and communication history
4. Run in CI

**D. Dependencies:** 13E (Top-level pipeline and controls), 12F (Intervention UI and AI pause)

**E. Expected output:** Green MVP scenario.

**F. Testing and verification:**
- Test passes offline
- Removing the approval step makes the send fail

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Added to CI
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 14E — UI end-to-end tests
**Complexity:** Medium · **Depends on:** 14D (Backend end-to-end test), 13F (Agent execution monitor UI), 6O (Proposal UI and approval), 11G (Unified communications UI), 12F (Intervention UI and AI pause) · **Release:** MVP

**A. Objective:** Protect the main user journey.

**B. Scope:** *Included:* Playwright happy path. *Excluded:* Visual regression.

**C. Implementation tasks:**
1. Add frontend/e2e/mvp.spec.ts
2. Journey: login, add organization, run research, build proposal, create campaign, approve draft, simulate reply, see intervention

**D. Dependencies:** 14D (Backend end-to-end test), 13F (Agent execution monitor UI), 6O (Proposal UI and approval), 11G (Unified communications UI), 12F (Intervention UI and AI pause)

**E. Expected output:** Browser test.

**F. Testing and verification:**
- Passes against the compose stack with fakes

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Added to CI or documented as a pre-release check
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 14F — Security smoke and tenant isolation suite
**Complexity:** Medium · **Depends on:** 14D (Backend end-to-end test) · **Release:** MVP

**A. Objective:** Verify the MVP can be trusted with real data.

**B. Scope:** *Included:* Isolation tests per table and endpoint, secret scan, dependency audit, auth rate limit, CORS. *Excluded:* RBAC (15A).

**C. Implementation tasks:**
1. Add tests/security/test_tenant_isolation.py iterating all tenant-scoped routes
2. Add gitleaks and pip and npm audit steps
3. Limit login attempts
4. Tighten CORS and body size

**D. Dependencies:** 14D (Backend end-to-end test)

**E. Expected output:** Security baseline.

**F. Testing and verification:**
- Second workspace cannot read or write any first-workspace record
- Secret scan clean

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Findings tracked
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 14G — MVP pilot and release checklist
**Complexity:** Medium · **Depends on:** 14E (UI end-to-end tests), 14F (Security smoke and tenant isolation suite), 14B (Settings and integrations page) · **Release:** MVP

**A. Objective:** Prove the MVP on real, low-risk data.

**B. Scope:** *Included:* Dry run to owned addresses, pilot with about 10 organizations, acceptance record. *Excluded:* Scaling.

**C. Implementation tasks:**
1. Create docs/MVP_ACCEPTANCE.md with the eight README success criteria
2. Dry run to owned mailboxes
3. Pilot with manual approval of everything
4. Record cost per organization and defects

**D. Dependencies:** 14E (UI end-to-end tests), 14F (Security smoke and tenant isolation suite), 14B (Settings and integrations page)

**E. Expected output:** Signed-off MVP.

**F. Testing and verification:**
- Every criterion checked with evidence
- Bounce and complaint rates within thresholds

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Defect list triaged into the tracker
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 15 — Security and Production (post-MVP)

*Goal:* Roles, privacy, audit, limits, observability, deployment, backup, readiness.

#### 15A — Role-based access control
**Complexity:** Medium · **Depends on:** 14F (Security smoke and tenant isolation suite) · **Release:** Post-MVP

**A. Objective:** Enforce who may do what.

**B. Scope:** *Included:* Roles (owner, admin, sales, viewer), permission matrix, dependency, UI hiding. *Excluded:* SSO.

**C. Implementation tasks:**
1. Add role to workspace_members
2. Create core/permissions.py and require_permission on every router
3. Document the matrix in docs/SECURITY.md
4. Hide forbidden actions in the UI

**D. Dependencies:** 14F (Security smoke and tenant isolation suite)

**E. Expected output:** Enforced permissions.

**F. Testing and verification:**
- Viewer cannot approve, send or edit suppression
- Matrix test covers every route

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Isolation suite still green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 15B — Audit logging
**Complexity:** Medium · **Depends on:** 15A (Role-based access control) · **Release:** Post-MVP

**A. Objective:** Tamper-evident record of sensitive actions.

**B. Scope:** *Included:* audit_logs, helper, owner-only viewer. *Excluded:* SIEM export.

**C. Implementation tasks:**
1. Create models/audit_log.py with migration
2. Log approvals, overrides, suppression removal, exports, role changes
3. Add owner-only page

**D. Dependencies:** 15A (Role-based access control)

**E. Expected output:** Audit trail.

**F. Testing and verification:**
- Each listed action writes one entry
- Entries cannot be edited through the API

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Retention set
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 15C — Data protection and privacy
**Complexity:** Medium · **Depends on:** 15A (Role-based access control) · **Release:** Post-MVP

**A. Objective:** Protect personal data and support deletion.

**B. Scope:** *Included:* Field encryption for sensitive fields, retention rules, export and erasure, log redaction. *Excluded:* Legal advice.

**C. Implementation tasks:**
1. Add core/crypto.py with key rotation support
2. Add retention job for declined organizations
3. Add export and erasure endpoints for a contact
4. Redact personal data in logs
5. Draft privacy notice text and flag for legal review against India's DPDP Act

**D. Dependencies:** 15A (Role-based access control)

**E. Expected output:** Privacy controls.

**F. Testing and verification:**
- Erasure removes personal fields but keeps suppression entry
- Logs contain no raw email bodies

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Legal review item opened
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 15D — Rate limiting and error handling
**Complexity:** Medium · **Depends on:** 14F (Security smoke and tenant isolation suite) · **Release:** Post-MVP

**A. Objective:** Resist abuse and degrade gracefully.

**B. Scope:** *Included:* Redis limits, request ids, circuit breakers for providers, uniform errors. *Excluded:* WAF.

**C. Implementation tasks:**
1. Create core/ratelimit.py
2. Add request-id middleware
3. Add circuit breaker around LLM, email and WhatsApp clients
4. Standardize error codes

**D. Dependencies:** 14F (Security smoke and tenant isolation suite)

**E. Expected output:** Resilience baseline.

**F. Testing and verification:**
- Burst requests receive 429
- Provider outage opens the breaker and jobs retry later

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Limits configurable
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 15E — Observability
**Complexity:** Medium · **Depends on:** 14G (MVP pilot and release checklist) · **Release:** Post-MVP

**A. Objective:** Know when something is wrong.

**B. Scope:** *Included:* JSON logs, error tracking, metrics endpoint, alerts. *Excluded:* Full tracing.

**C. Implementation tasks:**
1. Configure structured logging
2. Add error tracking (free tier)
3. Expose queue depth, job failures, cost per day
4. Alert on bounce spikes and budget burn

**D. Dependencies:** 14G (MVP pilot and release checklist)

**E. Expected output:** Visible system health.

**F. Testing and verification:**
- Forced exception appears in error tracking
- Metrics endpoint lists queue depth

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Alert contacts set
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 15F — Containerization and CI/CD
**Complexity:** Medium · **Depends on:** 15E (Observability) · **Release:** Post-MVP

**A. Objective:** Reproducible builds and deploys.

**B. Scope:** *Included:* Dockerfiles, deploy workflow, migration step. *Excluded:* Cloud provisioning.

**C. Implementation tasks:**
1. Add backend and frontend Dockerfiles
2. Add .github/workflows/deploy.yml building images
3. Run migrations as a separate job

**D. Dependencies:** 15E (Observability)

**E. Expected output:** Deployable images.

**F. Testing and verification:**
- Images run locally against compose
- Pipeline builds on tag

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Image sizes recorded
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 15G — Cloud deployment
**Complexity:** Medium · **Depends on:** 15F (Containerization and CI/CD) · **Release:** Post-MVP

**A. Objective:** Staging then production environment.

**B. Scope:** *Included:* Cloud Run or equivalent, managed Postgres, Redis, Qdrant Cloud, secrets, domain and TLS. *Excluded:* Autoscaling tuning.

**C. Implementation tasks:**
1. Provision staging first
2. Store secrets in the cloud secret manager
3. Deploy API, worker and frontend
4. Point the sending domain DNS per 9F
5. Document monthly cost estimate

**D. Dependencies:** 15F (Containerization and CI/CD)

**E. Expected output:** Live staging and production.

**F. Testing and verification:**
- Smoke test against staging passes
- Production rollout repeats the same steps

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Costs recorded in docs/COSTS.md
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 15H — Backup and recovery
**Complexity:** Medium · **Depends on:** 15G (Cloud deployment) · **Release:** Post-MVP

**A. Objective:** Be able to restore.

**B. Scope:** *Included:* Automated Postgres backups, Qdrant snapshots, restore drill. *Excluded:* Multi-region failover.

**C. Implementation tasks:**
1. Enable managed backups and a nightly dump to a bucket
2. Schedule Qdrant snapshots
3. Write a restore runbook and perform a restore into a scratch database

**D. Dependencies:** 15G (Cloud deployment)

**E. Expected output:** Tested recovery.

**F. Testing and verification:**
- Restore drill recovers a known record set

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Recovery time recorded
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 15I — Production readiness review
**Complexity:** Medium · **Depends on:** 15H (Backup and recovery), 15D (Rate limiting and error handling), 15C (Data protection and privacy), 15B (Audit logging) · **Release:** Post-MVP

**A. Objective:** Go or no-go checklist.

**B. Scope:** *Included:* Checklist, load smoke, rollback test, runbook. *Excluded:* New features.

**C. Implementation tasks:**
1. Create docs/PRODUCTION_CHECKLIST.md
2. Run a load smoke on key endpoints
3. Practice a rollback
4. Write docs/RUNBOOK.md

**D. Dependencies:** 15H (Backup and recovery), 15D (Rate limiting and error handling), 15C (Data protection and privacy), 15B (Audit logging)

**E. Expected output:** Signed checklist.

**F. Testing and verification:**
- Every checklist item has evidence

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Open risks accepted in writing
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 16 — Voice Agent (post-MVP)

*Goal:* AI voice calls with strict compliance gates.

#### 16A — Voice compliance and provider decision
**Complexity:** Small · **Depends on:** 14G (MVP pilot and release checklist) · **Release:** Post-MVP

**A. Objective:** Decide whether and how voice may be done lawfully and affordably.

**B. Scope:** *Included:* Written decision record only. *Excluded:* Production code.

**C. Implementation tasks:**
1. Document Indian telecom rules to verify with counsel (registration, do-not-disturb scrubbing, calling hours, recording consent, AI disclosure)
2. Compare 3 to 4 voice and telephony providers on cost per minute, Hindi quality and latency
3. Write docs/decisions/voice-provider.md

**D. Dependencies:** 14G (MVP pilot and release checklist)

**E. Expected output:** Decision record.

**F. Testing and verification:**
- Owner signs the decision

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Compliance gates listed as requirements for 16B
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 16B — Voice abstraction, data model and consent gates
**Complexity:** Medium · **Depends on:** 16A (Voice compliance and provider decision), 8G (Send policy engine) · **Release:** Post-MVP

**A. Objective:** Calls pass the same policy gate as every other channel.

**B. Scope:** *Included:* VoiceProvider interface, calls table, DND and hours checks, fake provider. *Excluded:* Real telephony.

**C. Implementation tasks:**
1. Create integrations/voice/base.py and fake.py
2. Create models/call.py with migration
3. Extend send policy with voice rules from 16A

**D. Dependencies:** 16A (Voice compliance and provider decision), 8G (Send policy engine)

**E. Expected output:** Voice contract.

**F. Testing and verification:**
- Number on suppression or outside hours is blocked

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Gates match the decision record
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 16C — Voice conversation logic
**Complexity:** Medium · **Depends on:** 16B (Voice abstraction, data model and consent gates), 11E (Response generation agent), 3F (Agent test harness) · **Release:** Post-MVP

**A. Objective:** A safe call script tested without telephony.

**B. Scope:** *Included:* Voice prompts, state machine, text simulator. *Excluded:* Provider calls.

**C. Implementation tasks:**
1. Create agents/voice/conversation.py
2. Flow: disclose AI, ask permission, one or two questions, value, interest check, close or transfer
3. Tools: end_call, request_human, schedule_callback
4. Build a scripted-caller simulator

**D. Dependencies:** 16B (Voice abstraction, data model and consent gates), 11E (Response generation agent), 3F (Agent test harness)

**E. Expected output:** Simulated calls.

**F. Testing and verification:**
- Caller saying "stop calling" ends the call and suppresses
- Caller asking for pricing triggers human request

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Replay tests green
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 16D — Provider integration and test calls
**Complexity:** Medium · **Depends on:** 16C (Voice conversation logic) · **Release:** Post-MVP

**A. Objective:** Real calls to your own phones.

**B. Scope:** *Included:* Adapter, webhooks, barge-in settings, warm transfer. *Excluded:* Calls to prospects.

**C. Implementation tasks:**
1. Create integrations/voice/<provider>.py
2. Handle call events
3. Configure interruption handling provider-side
4. Transfer to the owner's number on request

**D. Dependencies:** 16C (Voice conversation logic)

**E. Expected output:** Working test calls.

**F. Testing and verification:**
- Call to the owner's phone completes with a transcript
- Interruption does not break the flow

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Latency measured
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 16E — Post-call pipeline
**Complexity:** Medium · **Depends on:** 16D (Provider integration and test calls), 12A (Lead qualification agent) · **Release:** Post-MVP

**A. Objective:** Calls feed the same intelligence as messages.

**B. Scope:** *Included:* Transcript ingest, summary, classification, qualification, handover. *Excluded:* UI.

**C. Implementation tasks:**
1. Create jobs/ingest_call.py
2. Write transcript to communication logs
3. Run 11B and 12A
4. Set recording retention

**D. Dependencies:** 16D (Provider integration and test calls), 12A (Lead qualification agent)

**E. Expected output:** Call results in CRM.

**F. Testing and verification:**
- Interested call creates an intervention

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Retention enforced
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 16F — Voice UI
**Complexity:** Small · **Depends on:** 16E (Post-call pipeline), 11G (Unified communications UI) · **Release:** Post-MVP

**A. Objective:** Review calls.

**B. Scope:** *Included:* Call log, transcript viewer, audio player, campaign voice controls. *Excluded:* Live monitoring.

**C. Implementation tasks:**
1. Create app/(dashboard)/communications/calls/page.tsx
2. Add voice settings to campaigns

**D. Dependencies:** 16E (Post-call pipeline), 11G (Unified communications UI)

**E. Expected output:** Calls page.

**F. Testing and verification:**
- Transcript and audio open for a test call

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Access limited by role
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

### Phase 17 — Additional Channels (post-MVP)

*Goal:* SMS, forms, LinkedIn, Facebook and Instagram within each platform's rules.

#### 17A — SMS channel
**Complexity:** Medium · **Depends on:** 14G (MVP pilot and release checklist), 8G (Send policy engine) · **Release:** Post-MVP

**A. Objective:** Compliant SMS outreach.

**B. Scope:** *Included:* Provider adapter, registered templates, opt-out, dispatch branch. *Excluded:* Bulk marketing.

**C. Implementation tasks:**
1. Create integrations/sms/base.py and an adapter
2. Add template registry with registration ids
3. Handle stop keywords
4. Extend dispatch

**D. Dependencies:** 14G (MVP pilot and release checklist), 8G (Send policy engine)

**E. Expected output:** SMS sending.

**F. Testing and verification:**
- Unregistered template is blocked

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Cost recorded
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 17B — Website contact forms (human-assisted)
**Complexity:** Small · **Depends on:** 8F (Draft approval workflow), 14G (MVP pilot and release checklist) · **Release:** Post-MVP

**A. Objective:** Prepare form enquiries without automating submission.

**B. Scope:** *Included:* Draft text, task with URL, mark done, log. *Excluded:* Automated submission.

**C. Implementation tasks:**
1. Create task type form_enquiry
2. Draft through 8E
3. Owner marks submitted and the log is written

**D. Dependencies:** 8F (Draft approval workflow), 14G (MVP pilot and release checklist)

**E. Expected output:** Form task workflow.

**F. Testing and verification:**
- Completing a task creates a communication log

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] No automation of forms
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 17C — LinkedIn (human-assisted)
**Complexity:** Small · **Depends on:** 17B (Website contact forms (human-assisted)) · **Release:** Post-MVP

**A. Objective:** Support manual LinkedIn outreach.

**B. Scope:** *Included:* Drafts, copy button, profile link, paste-in replies. *Excluded:* Automating LinkedIn actions.

**C. Implementation tasks:**
1. Reuse the task workflow
2. Add paste-in reply that triggers classification

**D. Dependencies:** 17B (Website contact forms (human-assisted))

**E. Expected output:** Manual LinkedIn flow.

**F. Testing and verification:**
- Pasted reply is classified and linked to the lead

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Platform rules noted in docs
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

#### 17D — Facebook and Instagram messaging
**Complexity:** Medium · **Depends on:** 10D (WhatsApp inbound and opt-out), 11A (Threading and identity resolution) · **Release:** Post-MVP

**A. Objective:** Handle inbound business-page conversations.

**B. Scope:** *Included:* Graph API webhooks, replies within the allowed window, human-assisted first touch. *Excluded:* Cold automated messages.

**C. Implementation tasks:**
1. Reuse the Meta app from 10A
2. Add webhook handlers for both channels
3. Enforce the reply window in policy

**D. Dependencies:** 10D (WhatsApp inbound and opt-out), 11A (Threading and identity resolution)

**E. Expected output:** Social inbox.

**F. Testing and verification:**
- Message outside the window is blocked

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Appears in the unified timeline
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 18 — Clients, Projects and Support (post-MVP)

*Goal:* Convert leads, keep relationship history, deliver and support projects.

#### 18A — Lead to client conversion
**Complexity:** Medium · **Depends on:** 7B (Lead API and automatic stage hooks), 12G (Demo scheduling) · **Release:** Post-MVP

**A. Objective:** Convert without losing history.

**B. Scope:** *Included:* clients, client_contacts, client_relationship_history, conversion service. *Excluded:* UI.

**C. Implementation tasks:**
1. Create the three models with migration
2. Create services/conversion.py linking organization, lead history and communications
3. Move lead to Converted
4. Register in merge registry

**D. Dependencies:** 7B (Lead API and automatic stage hooks), 12G (Demo scheduling)

**E. Expected output:** Conversion API.

**F. Testing and verification:**
- Conversion keeps every earlier message and activity reachable

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Reversible by record
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 18B — Client profile UI
**Complexity:** Medium · **Depends on:** 18A (Lead to client conversion), 2D (Organization forms and profile shell) · **Release:** Post-MVP

**A. Objective:** See each client's story.

**B. Scope:** *Included:* Clients list and profile with timeline. *Excluded:* Feedback, projects.

**C. Implementation tasks:**
1. Create app/(dashboard)/clients/ pages
2. Timeline combines lead, communications, proposals

**D. Dependencies:** 18A (Lead to client conversion), 2D (Organization forms and profile shell)

**E. Expected output:** Clients page.

**F. Testing and verification:**
- Converted fixture client shows full history

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Search works
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 18C — Client feedback and testimonials
**Complexity:** Medium · **Depends on:** 18B (Client profile UI) · **Release:** Post-MVP

**A. Objective:** Keep verified feedback separate from internal opinions.

**B. Scope:** *Included:* client_feedback, internal assessment field, permission-to-publish tracking. *Excluded:* Public publishing.

**C. Implementation tasks:**
1. Create models/client_feedback.py with migration
2. Separate verified client feedback from internal notes
3. Store permission, scope and date
4. Only permitted items may be exported as case studies

**D. Dependencies:** 18B (Client profile UI)

**E. Expected output:** Feedback records.

**F. Testing and verification:**
- Unpermitted feedback cannot be exported

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] UI form added
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 18D — Projects and milestones
**Complexity:** Medium · **Depends on:** 18A (Lead to client conversion), 6G (Software Solution Builder (blueprint)) · **Release:** Post-MVP

**A. Objective:** Track delivery.

**B. Scope:** *Included:* projects, project_requirements, project_milestones, UI. *Excluded:* Billing.

**C. Implementation tasks:**
1. Create the three models with migration
2. Create a project from an approved blueprint
3. Build Projects and Delivery page

**D. Dependencies:** 18A (Lead to client conversion), 6G (Software Solution Builder (blueprint))

**E. Expected output:** Project tracking.

**F. Testing and verification:**
- Project created from proposal carries its requirements

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Delivered features list works
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 18E — Invoices and payments
**Complexity:** Medium · **Depends on:** 18D (Projects and milestones), 15A (Role-based access control) · **Release:** Post-MVP

**A. Objective:** Record billing manually.

**B. Scope:** *Included:* invoices, payments, due reminders to owner. *Excluded:* Payment gateway.

**C. Implementation tasks:**
1. Create the two models with migration
2. Restrict access via permissions
3. Add reminders to 12E

**D. Dependencies:** 18D (Projects and milestones), 15A (Role-based access control)

**E. Expected output:** Billing records.

**F. Testing and verification:**
- Overdue invoice notifies the owner

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Viewer role cannot see amounts
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 18F — Support and maintenance
**Complexity:** Medium · **Depends on:** 18D (Projects and milestones), 12B (Intervention and notification models) · **Release:** Post-MVP

**A. Objective:** Handle tickets and renewals.

**B. Scope:** *Included:* support_tickets, hosting and maintenance records, page. *Excluded:* Helpdesk integrations.

**C. Implementation tasks:**
1. Create models/support_ticket.py with migration
2. Add renewal dates with notifications
3. Build Support and Maintenance page

**D. Dependencies:** 18D (Projects and milestones), 12B (Intervention and notification models)

**E. Expected output:** Support tracking.

**F. Testing and verification:**
- Ticket lifecycle and renewal reminder both work

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] History linked to client
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 18G — Client Success Agent and client memory
**Complexity:** Medium · **Depends on:** 18F (Support and maintenance), 18C (Client feedback and testimonials), 5C (Retrieval API), 3F (Agent test harness) · **Release:** Post-MVP

**A. Objective:** Use history instead of starting from zero.

**B. Scope:** *Included:* Index client history, retrieval, agent summary and suggestions. *Excluded:* Auto-sending.

**C. Implementation tasks:**
1. Index relationship entries, project and ticket summaries into a client_memory collection
2. Create agents/client_success/summary.py
3. Suggest improvements as hypotheses

**D. Dependencies:** 18F (Support and maintenance), 18C (Client feedback and testimonials), 5C (Retrieval API), 3F (Agent test harness)

**E. Expected output:** Client history summaries.

**F. Testing and verification:**
- Summary for a fixture client cites real history items

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Tenant and client filters enforced
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 18H — Existing-client routing
**Complexity:** Medium · **Depends on:** 18G (Client Success Agent and client memory), 13D (Conversation subgraph) · **Release:** Post-MVP

**A. Objective:** Treat clients differently from prospects.

**B. Scope:** *Included:* Identity flag, routing branch, acquisition suppression for active clients. *Excluded:* Auto-replies.

**C. Implementation tasks:**
1. Mark clients in identity resolution
2. Add a branch in the conversation graph
3. Block acquisition campaigns to active clients in 8A

**D. Dependencies:** 18G (Client Success Agent and client memory), 13D (Conversation subgraph)

**E. Expected output:** Client-aware routing.

**F. Testing and verification:**
- Message from a client creates a client-success draft, not a sales reply

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Policy test added
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

### Phase 19 — Analytics and Optimization (post-MVP)

*Goal:* Campaign, cost and agent performance analytics.

#### 19A — Campaign and channel analytics
**Complexity:** Medium · **Depends on:** 14G (MVP pilot and release checklist) · **Release:** Post-MVP

**A. Objective:** Funnel and response analytics.

**B. Scope:** *Included:* API with time series and breakdowns. *Excluded:* UI.

**C. Implementation tasks:**
1. Create services/analytics_campaigns.py and api/analytics.py
2. Funnel, response, interest, template and channel breakdowns

**D. Dependencies:** 14G (MVP pilot and release checklist)

**E. Expected output:** Analytics API.

**F. Testing and verification:**
- Numbers match seeded data

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Indexes added for slow queries
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 19B — Cost tracking
**Complexity:** Medium · **Depends on:** 19A (Campaign and channel analytics), 3D (Agent execution logging and budgets) · **Release:** Post-MVP

**A. Objective:** Know the cost per prospect and per client.

**B. Scope:** *Included:* Cost ledger, attribution. *Excluded:* Billing the client.

**C. Implementation tasks:**
1. Create models/cost_entry.py with migration
2. Collect inference, discovery, email, WhatsApp and manual costs
3. Compute cost per qualified prospect and per client

**D. Dependencies:** 19A (Campaign and channel analytics), 3D (Agent execution logging and budgets)

**E. Expected output:** Cost metrics.

**F. Testing and verification:**
- Ledger total equals tracked executions

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Currency handling noted
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 19C — Agent and builder performance
**Complexity:** Medium · **Depends on:** 19A (Campaign and channel analytics), 18D (Projects and milestones) · **Release:** Post-MVP

**A. Objective:** Measure quality over time.

**B. Scope:** *Included:* Human correction capture, acceptance rates, estimate versus actual effort, guardrail violation rate. *Excluded:* Auto-tuning.

**C. Implementation tasks:**
1. Store owner corrections on classifications
2. Compute opportunity acceptance and proposal acceptance
3. Compare estimates with project actuals

**D. Dependencies:** 19A (Campaign and channel analytics), 18D (Projects and milestones)

**E. Expected output:** Quality metrics.

**F. Testing and verification:**
- A corrected label changes accuracy numbers

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Definitions documented
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 19D — Analytics UI
**Complexity:** Medium · **Depends on:** 19B (Cost tracking), 19C (Agent and builder performance) · **Release:** Post-MVP

**A. Objective:** View and export analytics.

**B. Scope:** *Included:* Page, charts, filters, CSV export. *Excluded:* Custom reports.

**C. Implementation tasks:**
1. Create app/(dashboard)/analytics/page.tsx
2. Charts with shadcn and recharts
3. CSV export

**D. Dependencies:** 19B (Cost tracking), 19C (Agent and builder performance)

**E. Expected output:** Analytics page.

**F. Testing and verification:**
- Filters change charts and export matches

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Loads within a few seconds on pilot data
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Medium

#### 19E — System monitoring view
**Complexity:** Small · **Depends on:** 15E (Observability), 19B (Cost tracking) · **Release:** Post-MVP

**A. Objective:** Operational health in the dashboard.

**B. Scope:** *Included:* Queue depth, failures, provider health, cost burn. *Excluded:* Paging.

**C. Implementation tasks:**
1. Add a monitoring section to Settings
2. Read metrics from 15E

**D. Dependencies:** 15E (Observability), 19B (Cost tracking)

**E. Expected output:** Monitoring panel.

**F. Testing and verification:**
- Simulated failure shows up

**G. Completion criteria:**
- [ ] Implementation tasks above are done and no unrelated files were changed
- [ ] Thresholds visible
- [ ] Tests pass (`make check`), documentation and tracker updated

**H. Estimated complexity:** Small

## 8. MVP implementation sequence

Build in this order. Each milestone ends with a demo you can check yourself before continuing.

| Milestone | Focus | Subphases | Count | You can demo |
|---|---|---|---|---|
| M1 | Foundation | 1A…1K | 11 | Login works, jobs run, CI is green, 13-section dashboard shell is live. |
| M2 | Organizations (manual path) | 2A…2G | 7 | Add, import, de-duplicate and merge organizations in the UI. |
| M3 | AI platform core | 3A…3F | 6 | Any agent can call a model, return validated output, be logged, be budget-capped and be tested offline. |
| M4 | Organization intelligence | 4A…4G | 7 | Run research on an organization and review sourced claims versus assumptions in the UI. |
| M5 | Knowledge base and industry packs | 5A…5E | 5 | Approved company knowledge is retrievable; industry packs load from files. |
| M6 | AI Software Solution Builder | 6A…6P | 16 | From one organization to an approved, exportable, guardrail-checked proposal. |
| M7 | Basic lead CRM | 7A, 7B, 7C | 3 | Every organization has a lead with a timeline and a pipeline board. |
| M8 | Discovery (optional before pilot) | 2H, 2I, 2J | 3 | Discover organizations from the dashboard. Can be moved anywhere after M2 if you want automated sourcing earlier. |
| M9 | Outreach and channels | 8A…10D | 19 | An approved email goes out through the policy gate, replies and bounces are captured, WhatsApp is permission-aware. |
| M10 | Conversations and human intervention | 11A…12G | 14 | A reply is classified, the owner is notified with a handover packet, and can take over. |
| M11 | Orchestration and release | 13A…14G | 13 | The whole pipeline runs with human gates, passes end-to-end and security checks, and survives a pilot. |

Milestone order is checked against the dependency list; M8 (discovery) can move earlier or later as long as it follows M2 and its own dependencies. The README MVP list (organization management, research, builder, proposals, email, basic WhatsApp, response classification, human notifications, basic CRM) maps to M2-M11. Because WhatsApp requires recorded opt-in for business-initiated messages, the MVP WhatsApp scope is mainly template messages to opted-in contacts, inbound handling and human-assisted tasks.

## 9. Risk and complexity assessment

| Area | Why it is risky | How the plan reduces it | Test boundary | Residual risk |
|---|---|---|---|---|
| Organization research and extraction | Web pages are inconsistent; LLMs invent plausible facts; sites block bots | Excerpt-must-appear check (4C), robots and SSRF rules (4A), status lifecycle (3E), contradiction checks and human confirm (4F) | Fixture pages with fabricated-excerpt test; never "sourced" without URL | Medium |
| Workflow discovery and business-process analysis | Internal processes are not public; output is hypothesis, not fact | All workflows start as hypothesized (6B); owner confirms with a note (6C); proposals word them "to be confirmed" (6K) | Replay tests assert no agent-created confirmed workflow | High |
| AI Software Solution Builder and blueprints | Generic or inflated output; scope creep; unsupported savings | Staged agents with schema validation (6B-6I), capability retrieval (6E), range estimates (6I), guardrail linter (6J), eval suite (6P) | Per-stage replay tests; industry differentiation test; banned-claim rate zero | High |
| Multi-agent LangGraph orchestration | Hard-to-debug state, runaway cost, partial failures | Agents proven alone first; graphs wrap service functions (13B-13D); checkpoints and interrupts (13A); budgets (3D); concurrency limit (13E) | Pause, resume and cancel tests per graph | Medium |
| RAG and long-term memory | Stale or unapproved knowledge answered as truth; cross-tenant leakage | Approval flag (5B), answerable flag (5C), tenant filter at store layer (5A), client memory later (18G) | Leak test; off-topic returns not answerable | Medium |
| Email deliverability and outreach compliance | Reputation damage, blocked domain, legal exposure | Single dispatch path (8G), suppression (8A), unsubscribe (9D), bounce handling (9E), DNS checker (9F), auto-pause (9H), warm-up, allow-list guard in dev (9A) | Policy rule tests; simulated bounce spike pauses sending | High |
| WhatsApp Business API | Opt-in rules, template approval, number quality rating, verification delays | Permission-gated sending with human-assisted fallback (10C), template catalog (10B), stop handling (10D) | No-opt-in produces a task, never a send | High |
| AI voice conversations | Telecom regulation, latency, disclosure, trust | Compliance decision first (16A), consent gates (16B), text simulation before telephony (16C), own-phone tests (16D) | Stop-request and pricing-request simulations | High |
| Lead qualification and human handover | Missed hot leads or false alarms | Bias to escalate (12A), idempotent interventions (12B), complete packet (12C), AI pause on takeover (12F) | Trigger fixture per README reason | Medium |
| CRM and client history | Lost history on merge or conversion | Merge registry with CI check (2G), conversion keeps references (18A) | Registry test fails if a table is forgotten | Medium |
| Security, permissions and multi-tenant isolation | Cross-tenant reads, leaked keys, over-broad access | workspace_id on every table from the start (1I), isolation suite (14F), RBAC (15A), audit (15B), encryption and erasure (15C) | Automated per-route isolation test in CI | High |
| Cost overrun (LLM, search, discovery) | Agent loops and large crawls can spend quickly | Daily budget cap (3D), per-run discovery cap (2I), page cap (4D), replay tests, fast model for development | Budget-exceeded tests | Medium |
| Laptop capacity (8GB RAM) | Docker plus Next dev server plus browser can exhaust memory | Memory limits (1B, 5A), hosted LLM and embeddings only, run Qdrant from Phase 5 onward, Playwright sparingly | Record memory use at 1B and 5A | Medium |
| Provider terms of service | Directory and map data licensing; platform automation rules | Interfaces keep sources replaceable (2H); CSV import of public directories; human-assisted LinkedIn and forms (17B, 17C) | Terms noted in each adapter doc | Medium |

Complexity summary: Small = 27, Medium = 109. The riskiest MVP units are 4C, 4D, 6B, 6E, 6G, 6I, 6J, 8G, 9E, 10C and 11B; each is isolated with its own tests and evaluation set.

## 10. External services and API dependencies

Check current pricing and terms before signing up; figures change.

| Service | Needed in | Credential | Cost | Business or account verification | Notes |
|---|---|---|---|---|---|
| LLM provider (Gemini, Anthropic, OpenAI or similar) | 3A | API key | Pay-per-use; some free tiers with limits | No | Use a fast, low-cost model for development; replay tests avoid spending |
| Embeddings provider | 5A | API key (or a small local model) | Low cost per use | No | API embeddings avoid local RAM use |
| Search API (Brave, Serper, Tavily or similar) | 4B | API key | Free tier often available | No | Pick one with a free tier for development |
| Google Places API | 2I | API key and billing account | Paid beyond free credit | No | Alternative: CSV import of public directories (verify licensing) |
| Email provider (Amazon SES, Postmark or Resend) | 9B | API key | Low cost per email | Domain verification; some require production-access approval | Needs a sending domain you control |
| Domain and DNS access | 9F, 15G | Registrar and DNS account | Domain cost | Ownership proof | Use a sending subdomain to protect the main domain |
| Meta WhatsApp Business Platform | 10A-10D | Access token, phone number id | Per-conversation charges; check current rates | Meta Business verification; template approval | Longest lead time of all services; start verification early |
| Tunnel for webhooks (ngrok or Cloudflare Tunnel) | 10A, 9E | Account | Free tier available | No | Development only |
| Error tracking (Sentry or similar) | 15E | DSN | Free tier available | No | Post-MVP |
| Cloud hosting (Cloud Run, managed Postgres, Redis) | 15G | Cloud account and billing | Paid | No | Post-MVP; estimate monthly cost in docs/COSTS.md |
| Qdrant Cloud (optional) | 15G | API key | Check current free and paid tiers | No | Self-host option exists |
| Voice and telephony provider | 16A, 16D | API key, phone numbers | Per-minute charges | Telecom registration likely required in India | Decision record first |
| SMS provider with registered templates | 17A | API key | Per-message charges | Template and sender registration | Post-MVP |
| Meta Graph API for Facebook and Instagram | 17D | App review and page tokens | Free API | App review | Reuses the WhatsApp Meta app |
| GitHub (repo and Actions) | 1K | Account | Free tier for private repos with limits | No | CI minutes are limited on free plans |

## 11. README coverage verification

Each README item is mapped to the subphase that delivers it. The generator that produced this file checks that every referenced ID exists and that every README database entity is named in its owning subphase.

### README phases versus this roadmap

| README phase | Roadmap location |
|---|---|
| 1 Project Foundation | Phase 1 (plus tenancy 1I and jobs 1J) |
| 2 Organization Management | Phase 2 (discovery 2H-2J after the manual path) |
| 3 Organization Intelligence | Phase 4, preceded by new Phase 3 (AI platform core) |
| 4 AI Software Builder | Phase 6, preceded by new Phase 5 (knowledge base) |
| 5 Outreach Engine | Phases 8, 9, 10 |
| 6 Conversation Intelligence | Phase 11 |
| 7 Voice Agent | Phase 16 (post-MVP, as the README MVP scope excludes it) |
| 8 Human Intervention | Phase 12 |
| 9 CRM and Client Management | Phase 7 (basic CRM, MVP) and Phase 18 (clients, projects, support, post-MVP) |
| 10 Analytics and Optimization | Phase 19 (MVP subset in 14A, system monitoring 15E) |
| 11 Security and Production | Phase 15 (tenant isolation in 1I and 14F earlier) |

### System modules A-K

| Module | Subphases |
|---|---|
| A. Organization Discovery | 2A, 2F, 2H, 2I, 2J (wrapped by 13B) |
| B. Organization Intelligence | 4A-4G (claim model 3E) |
| C. AI Software Solution Builder | 6A-6P, 13C |
| D. AI Client Acquisition Agent | 8E, 11E, 11F (voice variant 16C) |
| E. Multi-Channel Outreach Engine | 8A-8G, 9A-9H, 10A-10D, 16B, 17A-17D |
| F. Email Deliverability Engine | SPF/DKIM/DMARC 9F; validation 9C; bounces and complaints 9E; reputation 9H; duplicate and frequency checks 8G; unsubscribe and suppression 8A, 9D; personalized generation 8E; delivery analytics 9H, 19A |
| G. Conversation Intelligence | 8B, 11A-11G |
| H. Human Intervention System | 12A-12G |
| I. CRM and Lead Management | 7A-7C (all 11 stages in 7A) |
| J. Client Relationship and Reputation | 18A, 18B, 18C, 18G, 18H |
| K. Project and Support Management | 18D, 18E, 18F |

### Frontend navigation (13 sections)

| Section | Subphases |
|---|---|
| Overview | 14A |
| Organizations | 2C, 2D, 2J |
| AI Software Builder | 6N, 6O |
| Campaigns | 8D |
| Communications | 11G, 16F |
| Leads & CRM | 7C |
| Human Intervention | 12F |
| Clients & Reputation | 18B, 18C |
| Projects & Delivery | 18D |
| Support & Maintenance | 18F |
| Analytics | 19D, 19E |
| Agent Management | 5D, 13F, 14C |
| Settings | 14B, 15A |

### UI requirements

| Requirement | Subphases |
|---|---|
| Responsive layout and sidebar navigation | 1E |
| Search, filters and data tables | 2C |
| Organization profile pages | 2D, 4G |
| Unified conversation history | 11G |
| Campaign monitoring | 8D |
| Agent execution status | 13F |
| Real-time notifications | 12D, 12E |
| Human approval and handover controls | 8F, 12F |

### AI agents (13)

| Agent | Subphases |
|---|---|
| Lead Discovery Agent | 2H-2J (provider adapters; thin agent wrapper in 13B) |
| Organization Research Agent | 4C, 4D, 4E |
| Workflow Discovery Agent | 6B |
| Inefficiency Detection Agent | 6D |
| Software Solution Builder | 6G, 6H |
| Workload Impact Analyzer | 6I |
| Proposal Generator | 6K |
| Outreach Agent | 8E |
| Voice Conversation Agent | 16C-16E |
| Conversation Intelligence Agent | 11B, 11E |
| Lead Qualification Agent | 12A |
| Human Handover Agent | 12C |
| Client Success Agent | 18G |

### Communication channels (8)

| Channel | Subphases |
|---|---|
| Email | 9A-9H |
| WhatsApp | 10A-10D |
| AI voice calls | 16A-16F |
| SMS | 17A |
| LinkedIn | 17C (human-assisted) |
| Website contact forms | 17B (human-assisted) |
| Facebook | 17D |
| Instagram | 17D |

### Database entities

| Entity | Created in |
|---|---|
| users | 1G |
| organizations | 2A |
| organization_contacts | 2A |
| organization_profiles | 4D |
| organization_research | 4D |
| organization_workflows | 6A |
| software_opportunities | 6A |
| software_blueprints | 6A |
| automation_workflows | 6A |
| solution_proposals | 6A |
| campaigns | 8C |
| campaign_targets | 8C |
| communication_channels | 8B |
| communication_logs | 8B |
| conversation_sessions | 8B |
| leads | 7A |
| lead_activities | 7A |
| human_interventions | 12B |
| notifications | 12B |
| clients | 18A |
| client_contacts | 18A |
| client_feedback | 18C |
| client_relationship_history | 18A |
| projects | 18D |
| project_requirements | 18D |
| project_milestones | 18D |
| support_tickets | 18F |
| invoices | 18E |
| payments | 18E |
| agent_executions | 3D |
| agent_configurations | 14C |
| knowledge_documents | 5B |
| suppression_records | 8A |

Additional tables introduced by this roadmap: `workspaces`, `workspace_members` (1I), `jobs` (1J), `fetched_pages` (4A), `research_claims` (3E), `discovery_runs` (2H), `organization_merges` (2G), `message_drafts` (8F), `whatsapp_templates` (10B), `demos` (12G), `audit_logs` (15B), `calls` (16B), `cost_entries` (19B).

### Dashboard metrics and business metrics

| Metric | Subphases |
|---|---|
| Organizations discovered and researched | 14A |
| Organizations contacted | 14A |
| Email delivery and bounce rates | 9H, 14A |
| WhatsApp responses and calls completed | 14A (WhatsApp), 16F (calls) |
| Interested prospects | 14A |
| Demonstrations scheduled | 12G, 14A |
| Clients converted | 18A, 19A |
| Active projects and repeat clients | 18D, 19A |
| Campaign conversion rates | 19A |
| Business metrics: acquisition, software builder, operations, client relationships | 19A, 19B, 19C (MVP subset 14A) |

### Principles, data rules and development philosophy

| Principle | Where enforced |
|---|---|
| One canonical identity per organization | 2A, 2F, 2G |
| Multiple contacts per organization | 2A |
| Multiple campaigns and conversations per organization | 8B, 8C |
| Lead to client conversion preserves history | 18A |
| Every communication traceable | 8B (provider ids), 3D (agent execution links), 8G (decision log) |
| Opt-outs respected across channels | 8A, 9D, 10D, 11C |
| Sensitive client information protected | 1I, 14F, 15A, 15C |
| 1. Understand before recommending | 6M (stage prerequisites), 4F |
| 2. Discover complete workflows | 6B, 6H |
| 3. Multiple automation opportunities | 6E |
| 4. Prioritize by business impact | 6F |
| 5. Simple business language | 6K, 8E |
| 6. Estimates from data or stated assumptions | 6I |
| 7. No guaranteed replacement or unsupported percentages | 6J, 6I |
| 8. Humans in control of important decisions | 6C, 8F, 12F |
| 9. Complete client and communication history | 8B, 18A |
| 10. Protect client information and permissions | 15A, 15C |
| Proposal explains current workflow, proposed workflow, benefits, requirements, assumptions | 6K |
| Verified facts separated from assumptions | 3E, 4C, 4F, 6B |
| Keep verified feedback separate from internal assessments; permission for testimonials | 18C |
| Knowledge base with RAG and industry packs | 5A-5E |
| Modular, replaceable integrations | 2H, 3A, 5A, 9A, 10A, 16B (provider interfaces) |
| Structured LLM outputs | 3B |
| Observable and testable workflows | 3D, 3F, 13F, 15E |
| Reliability over agent complexity | No extra agents; draft-only default (11E); deterministic scoring (6F, 6I) |

## 12. Recommended first subphase

**Start with 1A — Repository audit and structure.** It has no dependencies, changes no application behavior, and turns the unknown repository state into a written baseline that every later decision relies on. Then continue with 1B, 1C and 1D, which are all small.
