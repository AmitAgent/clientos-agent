# backend

FastAPI modular monolith plus an ARQ worker and LangGraph graphs. Python 3.11 or newer, managed with [uv](https://docs.astral.sh/uv/). Everything in this folder is built; what remains is running it against real providers (see `docs/IMPLEMENTATION_TRACKER.md`).

## Layout

```
backend/
  app/
    main.py        create_app() factory; mounts every router
    core/          config, logging, errors, events, permissions, crypto, rate limits, circuit breakers, prompts
    db/            async engine and session, base model, tenancy mixin
    models/        SQLAlchemy models; every business table carries workspace_id
    schemas/       Pydantic request and response schemas
    api/           routers (one module per area) and api/webhooks/ (email, WhatsApp, SMS, voice, Meta)
    services/      business logic: research, builder, leads, outreach, send policy, consent, conversations, analytics ...
    agents/        LLM agents: org_research, builder, outreach, conversation, client_success, voice
    integrations/  provider adapters, each with a fake: llm, search, web, email, whatsapp, sms, social, voice, discovery, embeddings, vector
    graphs/        LangGraph: research, builder, conversation and the top-level pipeline, with Postgres checkpoints
    jobs/          ARQ worker, job registry and handlers, cron schedule
    prompts/       versioned prompt files: <name>/v<N>.md
    templates/     proposal HTML template and bundled fonts
  alembic/         migrations (apply from scratch with make db-migrate)
  evals/           agent eval harness and suites (research, builder, conversation classification)
  scripts/         CLI helpers behind the Makefile targets
  tests/           db/, e2e/, security/ and unit tests
```

## Running

```bash
make infra-up            # Postgres, Redis, Mailpit, Qdrant (from the repo root)
make backend-install     # uv sync
make db-migrate
make create-user         # owner account
make backend-dev         # http://127.0.0.1:8000, interactive docs at /docs
make worker              # background jobs; research, builder, sends and imports need it
```

Containers: one image runs as `api`, `worker`, `all` (both in one container, used on the free tier), `migrate` or `backup` (see `docker-entrypoint.sh`).

## Configuration

Required: `DATABASE_URL`, `REDIS_URL`. A missing one stops startup with a readable message. In production `JWT_SECRET` and `FIELD_ENCRYPTION_KEYS` are also required. Every variable is in `.env.example`.

Providers default to `fake`: `LLM_PROVIDER`, `SEARCH_PROVIDER`, `EMBEDDING_PROVIDER`, `DISCOVERY_PROVIDER`, `VOICE_PROVIDER`. Real adapters: Groq, Tavily, an OpenAI-compatible embeddings API, Qdrant, Google Places, Amazon SES, Meta Cloud (WhatsApp, Messenger, Instagram).

## Conventions

- Errors use the envelope `{"error": {"code": "...", "message": "..."}}`; raise `app.core.errors.AppError` for expected errors.
- Every business table is workspace-scoped; use `scoped_select` and `get_scoped`. A cross-workspace id returns 404.
- Every route needs a permission in `core/permissions.py`; an unmapped route fails closed. Roles: owner, admin, sales, viewer.
- Prompts are files. Never edit a version an agent uses; add `v<N+1>.md` and change the pin.
- Nothing is sent without an approved draft, passing consent, and the send policy (`services/send_policy.py`).
- New model modules must be imported in `app/models/__init__.py`. Create migrations with `make db-revision m="..."` and review them.

## Worker schedule

Cron jobs run in the worker: notification delivery every 5 minutes, alert checks every 15 minutes, nightly purges (audit log, declined personal data, call recordings), billing and renewal reminders, and the cost ledger sync.

## Tests and checks

```bash
make backend-test        # pytest; needs make infra-up (about 1,060 tests)
make backend-lint        # ruff
make backend-typecheck   # mypy
make eval p=groq s=example_claims   # agent evals against a real model (suites in evals/suites/)
```

Tests that talk to SMTP expect the Mailpit container from `make infra-up`. Tests use a separate `<database>_test` database that is created automatically.
