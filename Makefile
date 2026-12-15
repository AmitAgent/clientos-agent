.DEFAULT_GOAL := help
SHELL := /bin/bash

.PHONY: help check images app-up app-down backup restore-drill rotate-field-keys field-key check-repo infra-up infra-down infra-reset infra-verify backend-install backend-dev backend-test db-migrate db-downgrade db-revision create-user backfill-workspaces leads-backfill mail-ingest worker job-demo discover llm-smoke fetch search eval test-record backend-lint backend-typecheck frontend-install frontend-dev frontend-lint frontend-typecheck frontend-build frontend-format frontend-check

COMPOSE := docker compose -f infra/docker-compose.yml --env-file infra/.env

help: ## List available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

# `check` is the single gate for every subphase and is what CI runs.
# The backend tests need Postgres, so run `make infra-up` first.
check: check-repo backend-lint backend-typecheck backend-test frontend-check ## Run every check (needs make infra-up)

check-repo: ## Layout present, no secrets or build artifacts tracked
	@for d in backend frontend infra docs knowledge; do \
		test -d $$d || { echo "missing directory: $$d"; exit 1; }; \
	done
	@for f in docs/IMPLEMENTATION_ROADMAP.md docs/IMPLEMENTATION_TRACKER.md docs/REPO_AUDIT.md docs/ARCHITECTURE.md docs/DEV_SETUP.md infra/docker-compose.yml infra/.env.example backend/pyproject.toml backend/.env.example .github/workflows/ci.yml .pre-commit-config.yaml; do \
		test -f $$f || { echo "missing file: $$f"; exit 1; }; \
	done
	@bad=$$(git ls-files | grep -E '(^|/)(\.env(\..*)?|node_modules/|\.next/|__pycache__/|\.venv/|venv/)' | grep -v '\.env\.example$$' || true); \
	if [ -n "$$bad" ]; then echo "tracked files that must not be committed:"; echo "$$bad"; exit 1; fi
	@echo "check-repo: ok"

# --- Local infrastructure (1B) -------------------------------------------
infra/.env:
	@cp infra/.env.example infra/.env
	@echo "created infra/.env from infra/.env.example"

infra-up: infra/.env ## Start Postgres, Redis, Mailpit, Qdrant (waits until healthy)
	@$(COMPOSE) up -d --wait

infra-down: infra/.env ## Stop local infrastructure (data kept)
	@$(COMPOSE) down

infra-reset: infra/.env ## Stop local infrastructure and DELETE all local data
	@$(COMPOSE) down -v

infra-verify: ## Check Postgres, Redis, Mailpit and Qdrant respond
	@test "$$(docker exec clientos-postgres psql -U clientos -d clientos -tAc 'SELECT 1')" = "1" && echo "postgres: ok"
	@test "$$(docker exec clientos-redis redis-cli ping)" = "PONG" && echo "redis: ok"
	@test "$$(curl -fsS -o /dev/null -w '%{http_code}' http://127.0.0.1:8025)" = "200" && echo "mailpit: ok"
	@test "$$(curl -fsS -o /dev/null -w '%{http_code}' http://127.0.0.1:6333/readyz)" = "200" && echo "qdrant: ok"

# --- Backend (1C) ----------------------------------------------------------
backend-install: ## Install backend dependencies (needs uv)
	@cd backend && uv sync

backend/.env:
	@cp backend/.env.example backend/.env
	@echo "created backend/.env from backend/.env.example (check DATABASE_URL port)"

backend-dev: backend/.env ## Run the API with auto-reload on http://127.0.0.1:8000
	@cd backend && uv run uvicorn app.main:create_app --factory --reload

backend-test: ## Run backend tests (needs make infra-up)
	@cd backend && uv run pytest

backend-lint: ## Ruff lint and format check
	@cd backend && uv run ruff check . && uv run ruff format --check .

backend-typecheck: ## mypy (lenient)
	@cd backend && uv run mypy

# --- Database (1D) ---
db-migrate: ## Apply all migrations
	@cd backend && uv run alembic upgrade head

db-downgrade: ## Roll back all migrations
	@cd backend && uv run alembic downgrade base

db-revision: ## Create a migration: make db-revision m="message"
	@cd backend && uv run alembic revision --autogenerate -m "$(m)"

# --- Containers (15F) -------------------------------------------------------
images: ## Build the backend and frontend images and print their sizes
	@docker build -t clientos-backend:local --build-arg GIT_SHA=$$(git rev-parse --short HEAD) -f backend/Dockerfile .
	@docker build -t clientos-frontend:local frontend
	@docker image ls --format '{{.Repository}}:{{.Tag}}  {{.Size}}' | grep -E '^clientos-(backend|frontend):local'

app-up: infra/.env ## Run the built images against local infrastructure (UI :3001, API :8001)
	@$(COMPOSE) --profile app up -d --wait

app-down: infra/.env ## Stop the containerised app (infrastructure keeps running)
	@$(COMPOSE) --profile app stop api worker web

backup: ## Back up Postgres and Qdrant (make backup to=./backups or to=gs://bucket/prefix)
	@cd backend && uv run python -m scripts.backup --to $(or $(to),./backups)

restore-drill: ## Seed a scratch database, back it up, restore it and check it (15H)
	@cd backend && uv run python -m scripts.restore_drill --self-test

rotate-field-keys: ## Re-encrypt message bodies with the first FIELD_ENCRYPTION_KEYS key (15C)
	@cd backend && uv run python -m scripts.rotate_field_keys

field-key: ## Print a new field encryption key (15C)
	@cd backend && uv run python -c "from app.core.crypto import new_key; print(new_key())"

create-user: ## Create the owner account (prompts for email and password)
	@cd backend && uv run python -m scripts.create_user

backfill-workspaces: ## Create a default workspace for users that have none
	@cd backend && uv run python -m scripts.backfill_workspaces

leads-backfill: ## Give organizations without a lead one (make leads-backfill [w=<workspace-id>])
	@cd backend && uv run python -m scripts.backfill_leads $(if $(w),--workspace $(w),)

mail-ingest: ## Read replies waiting in Mailpit into conversations (9G, development)
	@cd backend && uv run python -m scripts.ingest_mail

worker: ## Run the background job worker (needs Redis from make infra-up)
	@cd backend && uv run python -m scripts.run_worker

job-demo: ## Queue a sample job and watch it (make job-demo t=always_fail)
	@cd backend && uv run python -m scripts.job_demo $(t)

discover: ## Run one discovery search and print it (make discover p=google_places n=5)
	@cd backend && uv run python -m scripts.discover --provider "$(p)" --quantity $(or $(n),10) \
		$(if $(t),--target-type "$(t)") $(if $(l),--location "$(l)") $(if $(i),--industry "$(i)") \
		$(if $(k),--keywords "$(k)")

llm-smoke: ## Send one prompt to the LLM provider (make llm-smoke p=groq tier=smart q="...")
	@cd backend && uv run python -m scripts.llm_smoke --provider "$(p)" --tier $(or $(tier),fast) \
		$(if $(q),--prompt "$(q)")

fetch: ## Fetch one public page and print the extracted text (make fetch u=https://... force=1)
	@cd backend && uv run python -m scripts.fetch_page "$(u)" $(if $(force),--force)

search: ## Find an organization's own pages (make search q="Name" c=City w=site.in p=tavily)
	@cd backend && uv run python -m scripts.search_org "$(q)" $(if $(c),--city "$(c)") \
		$(if $(s),--state "$(s)") $(if $(w),--website "$(w)") $(if $(p),--provider "$(p)")

eval: ## Run agent evals and write a report (make eval p=groq s=example_claims record=1)
	@cd backend && PYTHONPATH=. uv run python -m evals.run --provider "$(or $(p),fake)" \
		$(if $(s),--suite "$(s)") $(if $(record),--record) $(if $(min),--min-score $(min))

knowledge-import: ## Import knowledge/company/*.md into the knowledge base (make knowledge-import approve=1 w=<workspace-id>)
	@cd backend && uv run python -m scripts.import_company_knowledge $(if $(w),--workspace "$(w)") \
		$(if $(approve),--approve) $(if $(todo),--allow-todo)

test-record: ## Re-record LLM cassettes with the real LLM_PROVIDER (make test-record k=test_name)
	@cd backend && uv run pytest --record $(if $(k),-k "$(k)")

# --- Frontend (1E) ---------------------------------------------------------
frontend-install: ## Install frontend dependencies
	@cd frontend && npm install

frontend-dev: ## Run the dashboard on http://localhost:3000
	@cd frontend && npm run dev

frontend-lint: ## Lint the frontend
	@cd frontend && npm run lint

frontend-typecheck: ## Typecheck the frontend
	@cd frontend && npm run typecheck

frontend-build: ## Production build of the frontend
	@cd frontend && npm run build

frontend-format: ## Check Prettier formatting
	@cd frontend && npm run format:check

e2e-ui: ## Browser happy path (14E) against a running stack: E2E_BASE_URL, E2E_EMAIL, E2E_PASSWORD
	@cd frontend && npx playwright test

frontend-check: frontend-format frontend-lint frontend-typecheck frontend-build ## Format check, lint, typecheck and build
