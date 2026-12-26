# Temporary free-tier deployment (private beta)

**Status: temporary.** A best-effort, no-card setup for a 3 to 5 person private beta. The
long-term plan is Google Cloud Run (see `DEPLOYMENT.md`, 15G). Do not promise customers that
long-running AI jobs finish reliably here.

## Layout

| Piece | Service | Notes |
|---|---|---|
| Frontend | Render Free web service (Docker, `frontend/`) | Next.js standalone server with `/api` proxy routes |
| API and worker | Render Free web service (Docker, `backend/`, command `all`) | One container, one process each for FastAPI and ARQ |
| PostgreSQL | Neon Free | Direct host, `ssl=require` |
| Redis | Render Key Value Free | Internal URL; data can be wiped on restart |
| Vectors | None for now (`VECTOR_STORE=memory`) | Nothing persisted; Qdrant Cloud later (it asks for a payment method even for a free cluster) |
| CI | GitHub Actions (`ci.yml`) | `deploy.yml` targets Cloud Run: leave it disabled here |

## Limits that shape the design (checked December 2026; re-check before relying on them)

- **Render:** 750 free instance hours per workspace per month, shared by all free services.
  Services sleep after 15 minutes idle and take about 1 minute to wake. Local files are lost.
- **Neon:** 100 CU-hours per project per month. Scale to zero after 5 minutes, cannot be disabled.
  Keep the compute at 0.25 CU.
- **Upstash (not used):** 500K commands per month. ARQ polls every 0.5s by default, so it would
  use the quota in days. Adding a card upgrades the database to pay-as-you-go.
- **Qdrant (deferred):** creating a free cluster now requires a payment method (shown as not charged). A free cluster suspends after 1 week unused and is deleted after 4.

Consequences: no uptime pinger (keeping both services awake exceeds the hours and keeps Neon
running); nightly cron jobs (purges, billing reminders, cost sync) only run if the service is
awake at that time; the first request after idle is slow.

## Deploy

1. **Code.** Merge the branch containing this file into `main`; Render deploys `main`.
2. **Secrets.** Generate `JWT_SECRET`, `METRICS_TOKEN` and `FIELD_ENCRYPTION_KEYS` (see
   `infra/deploy/provision.sh` for the key format). Store them in a password manager.
3. **Neon.** Create a project, copy the *direct* (not `-pooler`) connection string and convert it:
   `postgresql+asyncpg://USER:PASS@HOST/neondb?ssl=require` (no `sslmode`, no `channel_binding`).
   Set the compute to 0.25 CU (min and max).
4. **Migrate** from your machine:
   ```bash
   cd backend
   DATABASE_URL='postgresql+asyncpg://...?ssl=require' uv run alembic upgrade head
   ```
5. **Qdrant (skipped for now).** Use `VECTOR_STORE=memory`. Knowledge indexing and retrieval are
   lost whenever the service sleeps or restarts, so knowledge-based features come back empty
   until you re-upload. See "Adding Qdrant later".
6. **Render Key Value.** Free plan, same region as the services; keep the *internal* URL.
7. **Backend service.** New Web Service, Docker, Root Directory empty (repo root), Dockerfile Path `./backend/Dockerfile`, Free, Docker Command `all`
   (if Render replaces the entrypoint, use `docker-entrypoint.sh all`), health check `/health`.
8. **Frontend service.** New Web Service, Docker, root `frontend`, Free, health check `/login`,
   variable `API_URL` = the backend URL.
9. **Cross-wire** on the backend: `APP_BASE_URL` and `CORS_ORIGINS` = frontend URL,
   `PUBLIC_BASE_URL` = backend URL.
10. **Create the owner:** run `make create-user` (check the Makefile for its arguments) with
    `DATABASE_URL` pointing at Neon, then log in.

## Updating an existing deployment

Render deploys `main` as soon as a pull request is merged, and the `all` command does **not** run
migrations. When a release contains new files in `backend/alembic/versions/`:

1. Take a `pg_dump` of the Neon database.
2. **Before merging**, check out the pull request's branch and run the command from step 4 above
   against Neon. Migrations are written so that the
   previous release keeps working (see `DEPLOYMENT.md`). If the change is
   already merged, pull `main` and run it now.
3. Check it: `uv run alembic current` with the same `DATABASE_URL` shows the revision marked `(head)`.
4. Merge, then open `/health/db`.

## Backend environment variables

| Variable | Value |
|---|---|
| `APP_ENV` | `production` (requires `JWT_SECRET` and `FIELD_ENCRYPTION_KEYS`) |
| `DATABASE_URL` | Neon URL from step 3 |
| `REDIS_URL` | Render Key Value internal URL |
| `JWT_SECRET`, `FIELD_ENCRYPTION_KEYS`, `METRICS_TOKEN` | generated in step 2 |
| `FORWARDED_ALLOW_IPS` | `*` |
| `WEB_CONCURRENCY` | `1` |
| `VECTOR_STORE` | `memory` (leave `QDRANT_URL` and `QDRANT_API_KEY` unset) |
| `LLM_PROVIDER`, `GROQ_API_KEY` | `groq`, your key |
| `SEARCH_PROVIDER`, `TAVILY_API_KEY` | `tavily` and key, or leave `fake` |
| `EMBEDDING_PROVIDER`, `EMBEDDING_API_KEY` | your provider, or leave `fake` |
| `PUBLIC_BASE_URL`, `APP_BASE_URL`, `CORS_ORIGINS` | step 9 |

Leave the email provider on `fake` or the dev sink and keep `ALLOWED_RECIPIENTS` set until the
14G pilot to your own mailboxes is recorded in `docs/MVP_ACCEPTANCE.md`.

## Verify

```bash
curl https://<api>.onrender.com/health      # first call after idle takes about a minute
curl https://<api>.onrender.com/health/db
API_BASE=https://<api>.onrender.com WEB_BASE=https://<web>.onrender.com \
SMOKE_EMAIL=... SMOKE_PASSWORD=... infra/deploy/smoke.sh
```

Also: run one background job (for example a small CSV import) and confirm it finishes; create two
workspaces and confirm neither can read the other's data.

## Operate

- Check Render hours, Neon CU-hours and Qdrant activity weekly.
- Add no payment method on any provider (Upstash and Qdrant upgrade or bill once one is added).
- Backups: `scripts/backup.py` targets `gs://` and is not used here. Rely on Neon's restore
  history and take a manual `pg_dump` before risky changes.
- Proposal PDF export is off (image built without Chromium).
- LLM, search, embedding, SES and WhatsApp usage is billed by those providers: this setup is
  free to host, not free to run.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Database connection error | URL still has `sslmode=`, or uses the `-pooler` host |
| Container killed or restarting | Out of 512 MB RAM: check `WEB_CONCURRENCY=1` and a Chromium-free image |
| Login works, pages fail | Wrong `API_URL` or `CORS_ORIGINS` |
| Jobs stay queued | Worker not running (read the startup logs) or Redis URL wrong |
| Knowledge or retrieval empty | Expected with `VECTOR_STORE=memory` after a sleep or restart: re-upload the knowledge. With Qdrant: cluster suspended, reactivate it and re-ingest |

## Adding Qdrant later

1. Create a Free cluster at cloud.qdrant.io (a payment method is required, free clusters are not
   charged; choose Seoul, the closest free region to Singapore) and an API key.
2. On the backend service set `VECTOR_STORE=qdrant`, `QDRANT_URL` and `QDRANT_API_KEY`.
3. Re-ingest the knowledge documents from the dashboard.
4. Open the Qdrant dashboard at least weekly so the cluster does not suspend.

## Leaving the free tier

Switch to Cloud Run (`DEPLOYMENT.md`) or paid Render instances, move Redis to a persistent
service, and re-enable Chromium (`--build-arg WITH_CHROMIUM=true`) when PDF export is needed.
Delete this file once that is done.
