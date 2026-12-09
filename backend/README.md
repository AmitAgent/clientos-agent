# backend

FastAPI modular monolith plus an ARQ worker. Scaffolded in subphase **1C**.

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
