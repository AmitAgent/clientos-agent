# ClientOS AI — Developer Setup

Living document. Covers running the whole stack locally. For what each part does, see the [root README](../README.md); for the current state of every subphase, see [IMPLEMENTATION_TRACKER.md](IMPLEMENTATION_TRACKER.md).

## Prerequisites

- Docker Desktop (or Docker Engine with the Compose plugin)
- GNU Make

## Docker memory cap (8GB laptops)

Target laptop: 8GB RAM. Cap Docker at about **3GB**:

- **Docker Desktop (Windows/macOS):** Settings → Resources → Memory → set to about 3 GB → Apply & Restart.
- **WSL2 backend (Windows):** create or edit `%UserProfile%\.wslconfig`:
  ```ini
  [wsl2]
  memory=3GB
  ```
  then run `wsl --shutdown` and restart Docker Desktop.
- **Linux:** containers use host memory directly; the per-service `mem_limit` values below still apply.

Per-service limits in `infra/docker-compose.yml`:

| Service | Limit | Notes |
|---|---|---|
| Postgres 16 | 512 MB | |
| Redis 7 | 128 MB | `maxmemory` 96 MB, `noeviction` so queued jobs are never silently dropped |
| Mailpit | 64 MB | fake SMTP inbox |
| Qdrant 1.15 | 768 MB | vector store for the knowledge base (5A); about 160 MB idle |

By default the backend, worker and Next.js run on the host, not in containers. The `app` Compose profile can run them as containers too (see "Running the built images").

## Local infrastructure

```bash
cp infra/.env.example infra/.env   # first time only
make infra-up                       # start Postgres, Redis, Mailpit, Qdrant and wait until healthy
make infra-down                     # stop; data is kept in named volumes
make infra-reset                    # stop and DELETE all local data
```

| Service | Host address |
|---|---|
| Postgres | `127.0.0.1:5432` (user `clientos`, db `clientos`) |
| Redis | `127.0.0.1:6379` |
| Mailpit SMTP | `127.0.0.1:1025` |
| Mailpit UI | http://127.0.0.1:8025 |
| Qdrant REST | http://127.0.0.1:6333 (dashboard at /dashboard) |

All ports bind to `127.0.0.1` only. Credentials in `.env.example` are dev-only.

## Verifying the infrastructure

```bash
make infra-verify
```

This checks Postgres (`SELECT 1` through `psql`), Redis (`PONG`), the Mailpit UI on port 8025 and Qdrant on port 6333. The equivalent manual commands for the first three are:

```bash
docker exec clientos-postgres psql -U clientos -d clientos -tAc "SELECT 1"
docker exec clientos-redis redis-cli ping
curl -fsS -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8025
```

## Troubleshooting

- **Port already in use:** change the matching `*_PORT` in `infra/.env` and rerun `make infra-up`.
- **Containers killed (exit 137):** Docker is out of memory; raise the Docker cap slightly or close other apps.
- **Start clean:** `make infra-reset && make infra-up`.

## Backend (FastAPI)

Requires [uv](https://docs.astral.sh/uv/) and Python 3.11 or newer.

```bash
make backend-install
make backend-dev
```

`make backend-dev` creates `backend/.env` from `backend/.env.example` on first run. **If you changed `POSTGRES_PORT` in `infra/.env`** (for example because 5432 is taken by another project), set the same port in `DATABASE_URL` inside `backend/.env`.

Check it works:

```bash
curl http://127.0.0.1:8000/health    # {"status":"ok"}
curl http://127.0.0.1:8000/version
make backend-test
```

## Database and migrations (1D)

- `make db-migrate` applies migrations; `make db-downgrade` rolls everything back.
- `make db-revision m="add organizations"` autogenerates a migration. Always review it.
- Tests use a separate database named `<your database>_test` on the same server. It is created automatically.
- New model modules must be imported in `backend/app/models/__init__.py`.

## Authentication (1G)

- Create the owner account with `make create-user`. There is no public sign-up.
- `POST /auth/login` (JSON `email`, `password`) returns a bearer token; `GET /auth/me` returns the current user.
- Set `JWT_SECRET` in `backend/.env` (`openssl rand -hex 32`). It is required when `APP_ENV=production`.
- Wrong password, unknown email and inactive user all return the same generic 401.

## Background jobs (1J)

- Start the worker with `make worker` (needs Redis from `make infra-up`). Watch a sample job with `make job-demo`, or `make job-demo t=always_fail` to see retries.
- Add a job type with `@job("name")` in `backend/app/jobs/` and import its module in `registry._load_builtin_handlers()`.
- Queue work with `enqueue_job(session, workspace_id, "name", payload)`. Check status with `GET /jobs/{id}` (scoped to your workspace).
- A failing job is retried up to `JOB_MAX_TRIES` times with a growing delay, then stored as `failed` with its error.
- Handlers should be safe to run twice, because a retry repeats the whole handler.

## Frontend (1E)

Needs Node 20 or newer.

```bash
make frontend-install   # npm install in frontend/
make frontend-dev       # http://localhost:3000
make frontend-check     # lint, typecheck, production build
```

Manual check: open every sidebar link, then narrow the window below 768px. The sidebar should collapse into a menu button that opens a drawer, which closes on navigation, Escape or the backdrop.

## Frontend to backend connection (1F)

```bash
cp frontend/.env.example frontend/.env.local   # NEXT_PUBLIC_API_URL, default http://127.0.0.1:8000
make backend-dev                               # terminal 1 (needs make infra-up for the database routes)
make frontend-dev                              # terminal 2
```

Open http://localhost:3000. The Overview page shows a badge: green "Backend online" with the backend running. Stop the backend and within about 15 seconds the badge turns red "Backend offline". The browser console should show no CORS errors. If you serve the frontend from another origin, add it to `CORS_ORIGINS` in `backend/.env`.

All frontend requests go through `frontend/src/lib/api.ts`; do not call `fetch` against the backend anywhere else.

## Contributing and checks (1K)

One command gates every change:

```bash
make infra-up     # the backend tests need Postgres
make check        # repo hygiene, ruff, mypy, backend tests, Prettier, ESLint, tsc, next build
```

CI (`.github/workflows/ci.yml`) runs the same checks on every push to `main` and on every pull request, with Postgres 16, Redis 7 and Qdrant as service containers. Run `make check` before every commit.

Fixing failures:

- Backend format or lint: `cd backend && uv run ruff check --fix . && uv run ruff format .`
- Frontend format: `cd frontend && npm run format`
- Type errors: mypy is lenient (untyped functions are not checked). Prefer fixing the type; use `# type: ignore[code]` with a reason only when a library's types are wrong.

Optional pre-commit hooks (fix formatting automatically on commit):

```bash
pip install pre-commit
pre-commit install
```

Before merging to `main`, confirm the GitHub Actions run is green.

## Running the whole app locally

Use three terminals after `make infra-up`, `make db-migrate` and `make create-user`:

```bash
make backend-dev     # API on :8000
make worker          # research, builder, sends, imports and notifications run here
make frontend-dev    # dashboard on :3000
```

The worker is required for anything that shows a progress bar (research, builder stages, pipeline runs, CSV import, outreach drafts, email and WhatsApp sends). If a run sits at "queued", the worker is not running.

With the default `fake` providers the whole flow works offline: add an organization, start a pipeline run from its profile, and review the generated research, proposal and drafts. The fake model returns canned output, so the content is only useful for checking that the screens and gates work.

## Using real providers

Set these in `backend/.env`, restart the API and worker, then run the matching smoke command.

| Provider | Settings | Check |
|---|---|---|
| LLM | `LLM_PROVIDER=groq`, `GROQ_API_KEY` | `make llm-smoke p=groq tier=smart q="hello"` |
| Search | `SEARCH_PROVIDER=tavily`, `TAVILY_API_KEY` | `make search q="Name" c=City p=tavily` |
| Embeddings | `EMBEDDING_PROVIDER`, `EMBEDDING_API_KEY` | upload a document on the Knowledge page and wait for "indexed" |
| Discovery | `DISCOVERY_PROVIDER=google_places`, `GOOGLE_PLACES_API_KEY` | `make discover p=google_places n=5` |
| Email | SES settings in `docs/EMAIL_SETUP.md` | Settings, Integrations, send a test email |

Then fill in `knowledge/company/*.md` and run `make knowledge-import approve=1 w=<workspace-id>` so drafts and proposals are grounded in your own services and pricing (`docs/KNOWLEDGE_SETUP.md`). Settings, Integrations shows the status of every provider without exposing keys.

## Running the built images

```bash
make images     # build the backend and frontend images and print their sizes
make app-up     # UI on http://localhost:3001, API on http://localhost:8001
make app-down
```

## Browser test (14E)

With a stack running, `E2E_BASE_URL=http://localhost:3000 E2E_EMAIL=... E2E_PASSWORD=... make e2e-ui` runs the Playwright journey in `frontend/e2e/`.

## Backups and recovery

`make backup to=./backups` dumps Postgres and snapshots Qdrant; `make restore-drill` restores into a scratch database and compares every table. See `docs/RUNBOOK.md`.
