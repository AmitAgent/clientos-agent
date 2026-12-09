# backend

FastAPI modular monolith plus an ARQ worker. The API skeleton (1C) is in place; the other folders below arrive in later subphases.

Planned layout (see `docs/IMPLEMENTATION_ROADMAP.md`, section 7):

```
backend/
  app/
    core/          config, logging, domain events
    db/            engine, session, base model, tenancy mixin
    models/        SQLAlchemy models
    schemas/       Pydantic request/response schemas
    api/           FastAPI routers
    services/      business logic
    agents/        LLM agents (plain service functions first)
    integrations/  provider adapters (LLM, email, WhatsApp, search ...)
    jobs/          ARQ worker and job registry
    graphs/        LangGraph orchestration (Phase 13)
    prompts/       versioned prompt files
  alembic/         migrations
  scripts/         CLI helpers
  tests/
```

## Running (1C)

```bash
make backend-install   # uv sync
make backend-dev       # copies .env.example to .env on first run, then serves http://127.0.0.1:8000
make backend-test      # pytest
```

Endpoints: `GET /health`, `GET /version`. Interactive docs at `/docs`.

Errors always use the envelope `{"error": {"code": "...", "message": "..."}}`; raise `app.core.errors.AppError` for expected errors.
Required variables (`DATABASE_URL`, `REDIS_URL`) have no defaults: a missing one stops startup with a readable message.
Every variable is listed in `.env.example`.
