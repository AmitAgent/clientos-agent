# clientos-agent

ClientOS AI is an AI-assisted client acquisition and solution-building platform. It finds organizations, researches them from their own public pages, designs a customized software proposal, drafts consent-checked outreach, handles replies, and hands the conversation to the owner when a human is needed. Nothing is sent without owner approval.

**Status (December 2026):** every phase of the roadmap (1 to 19) has code in `main`. 88 of 136 subphases are fully verified (`Done`); 46 are built and tested with fakes but still wait for a real-provider run or a browser check (`Partial`); 2 wait on accounts only the owner can create (`Blocked`). See [the tracker](docs/IMPLEMENTATION_TRACKER.md) for each subphase.

## What is in the box

| Area | What it does |
|---|---|
| Organizations | CRUD, CSV import, duplicate detection and merge, Google Places discovery |
| Research | Fetches an organization's own pages, extracts sourced claims, classifies the industry, flags weak or conflicting facts |
| Knowledge and RAG | Company knowledge and industry packs, approved-only retrieval with an explicit "no answer" |
| AI Software Builder | Workflows, inefficiencies, opportunities, blueprint, automation design, impact ranges, guardrail-linted proposal (HTML and PDF, English or Hindi) |
| Leads and CRM | Eleven stages with enforced transitions, board and table views |
| Outreach | Campaigns, consent and suppression, drafts with approval, one send policy for every channel |
| Channels | Email (SES, SMTP dev sink), WhatsApp (Meta Cloud), SMS, website forms and LinkedIn (human-assisted), Messenger and Instagram, voice (fake provider only) |
| Conversations | Identity resolution, reply classification, opt-out handling, grounded reply drafts, conversation memory |
| Human intervention | Escalation rules, handover packets, notifications, AI pause, demo scheduling |
| Orchestration | LangGraph research, builder and conversation subgraphs and a pipeline run with pause, cancel and retry |
| Clients | Lead to client conversion, projects, invoices recorded by hand, support tickets, renewals |
| Operations | Roles (owner, admin, sales, viewer), hash-chained audit log, field encryption, rate limits, metrics, backups |

All external providers sit behind an interface and default to a deterministic `fake`, so the whole app runs locally with no keys. Set a provider and its key to use the real one (see [Providers](#providers)).

## Repository layout

| Path | Purpose |
|---|---|
| `backend/` | FastAPI app, ARQ worker, LangGraph graphs, Alembic migrations, tests ([backend/README.md](backend/README.md)) |
| `frontend/` | Next.js dashboard with 13 sections ([frontend/README.md](frontend/README.md)) |
| `infra/` | Docker Compose for local infrastructure and the containerised app; Cloud Run scripts ([infra/README.md](infra/README.md)) |
| `knowledge/` | Industry packs, taxonomy, estimation rate card and company knowledge templates ([knowledge/README.md](knowledge/README.md)) |
| `docs/` | Roadmap, tracker, architecture, setup guides, runbook, security and privacy |
| `.github/workflows/` | `ci.yml` (every push and pull request) and `deploy.yml` (version tags, Cloud Run) |

## Quick start

Needs Docker, GNU Make, [uv](https://docs.astral.sh/uv/) and Node 20 or newer.

```bash
cp infra/.env.example infra/.env
make infra-up            # Postgres, Redis, Mailpit, Qdrant
make backend-install
make db-migrate
make create-user         # the owner account; there is no public sign-up
make backend-dev         # API on http://127.0.0.1:8000 (docs at /docs)
make worker              # second terminal: background jobs
make frontend-install
make frontend-dev        # third terminal: http://localhost:3000
```

Sign in with the account you created. With the default `fake` providers you can add an organization, run a research and builder pipeline on it, and review the drafts. Details and troubleshooting: [docs/DEV_SETUP.md](docs/DEV_SETUP.md).

## Providers

| Need | Setting | Real option |
|---|---|---|
| LLM | `LLM_PROVIDER` | `groq` with `GROQ_API_KEY` ([LLM_SETUP](docs/LLM_SETUP.md)) |
| Web search | `SEARCH_PROVIDER` | `tavily` with `TAVILY_API_KEY` ([SEARCH_SETUP](docs/SEARCH_SETUP.md)) |
| Embeddings | `EMBEDDING_PROVIDER` | OpenAI-compatible endpoint ([KNOWLEDGE_SETUP](docs/KNOWLEDGE_SETUP.md)) |
| Vector store | `VECTOR_STORE` | `qdrant` (default) or `memory` for throwaway runs |
| Discovery | `DISCOVERY_PROVIDER` | `google_places` ([DISCOVERY_SETUP](docs/DISCOVERY_SETUP.md)) |
| Email | see EMAIL_SETUP | Amazon SES ([EMAIL_SETUP](docs/EMAIL_SETUP.md)) |
| WhatsApp, SMS, social | see CHANNELS_SETUP | Meta Cloud API ([WHATSAPP_SETUP](docs/WHATSAPP_SETUP.md), [CHANNELS_SETUP](docs/CHANNELS_SETUP.md)) |
| Voice | `VOICE_PROVIDER` | None yet; the fake provider and every compliance gate are tested ([VOICE_SETUP](docs/VOICE_SETUP.md)) |

Every variable is listed in `backend/.env.example`.

## Checks

```bash
make infra-up
make check               # repo hygiene, ruff, mypy, backend tests, Prettier, ESLint, tsc, next build
make e2e-ui              # browser happy path against a running stack (needs E2E_BASE_URL, E2E_EMAIL, E2E_PASSWORD)
```

The backend has about 1,060 tests, including an end-to-end MVP flow (`tests/e2e`), a security suite and a tenant-isolation sweep over every route with a path parameter. CI runs the same checks with Postgres, Redis and Qdrant as service containers. Run `make check` before every commit.

## Docs

| Start here | |
|---|---|
| [Developer setup](docs/DEV_SETUP.md) | Run everything locally |
| [Implementation tracker](docs/IMPLEMENTATION_TRACKER.md) | Source of truth for progress |
| [Institute OS acquisition](docs/INSTITUTE_OS_ACQUISITION.md) | Introducing the existing product to schools and coaching institutes |
| [Implementation roadmap](docs/IMPLEMENTATION_ROADMAP.md) | Scope and completion criteria for every subphase |
| [Architecture](docs/ARCHITECTURE.md) | Data model, APIs, agents, graphs |
| [MVP acceptance](docs/MVP_ACCEPTANCE.md) | The eight MVP criteria and the pilot procedure |

| Operate | |
|---|---|
| [Deployment](docs/DEPLOYMENT.md), [free tier](docs/DEPLOYMENT_FREE.md) | Cloud Run plan and the temporary Render and Neon setup |
| [Production checklist](docs/PRODUCTION_CHECKLIST.md), [runbook](docs/RUNBOOK.md) | Go or no-go and day-to-day operation |
| [Security](docs/SECURITY.md), [privacy notice](docs/PRIVACY_NOTICE.md), [observability](docs/OBSERVABILITY.md) | |
| [Costs](docs/COSTS.md), [analytics](docs/ANALYTICS.md), [estimation](docs/ESTIMATION.md), [eval notes](docs/EVAL_NOTES.md) | |
| [Repository audit](docs/REPO_AUDIT.md) | Historical snapshot from subphase 1A |
