# ClientOS AI — Developer Setup

Living document. Extended by later subphases (backend 1C, frontend 1E, and so on).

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

The backend, worker and Next.js run on the host, not in containers.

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

This runs the three checks from the 1B test plan: `SELECT 1` through `psql` returns `1`, `redis-cli ping` returns `PONG`, and the Mailpit UI answers on port 8025. The equivalent manual commands are:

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
