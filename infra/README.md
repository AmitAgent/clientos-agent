# infra

Local infrastructure and deployment scripts.

## Local (Docker Compose)

`docker-compose.yml` starts the services the backend needs. Copy `.env.example` to `.env`, then use the Makefile from the repo root.

| Service | Purpose | Host address (127.0.0.1 only) |
|---|---|---|
| `postgres` 16 | Database | 5432 |
| `redis` 7 | Job queue, rate limits, realtime | 6379 |
| `mailpit` | Fake SMTP inbox for development | SMTP 1025, UI 8025 |
| `qdrant` 1.15 | Vector store for the knowledge base | 6333 |

```bash
make infra-up        # start and wait until healthy
make infra-verify    # check every service responds
make infra-down      # stop, keep data
make infra-reset     # stop and DELETE local data
```

The `app` profile also runs the built images (`migrate`, `api`, `worker`, `web`): `make images`, `make app-up` (UI on :3001, API on :8001), `make app-down`.

Data lives in named Docker volumes, never in this folder. See `docs/DEV_SETUP.md` for memory limits and troubleshooting.

## Deploy scripts (`infra/deploy/`)

| File | Purpose |
|---|---|
| `provision.sh` | Google Cloud: Artifact Registry, Cloud SQL with backups, buckets, Secret Manager, service accounts, keyless GitHub deploys |
| `cloudrun.sh` | Deploy the API, worker and web to Cloud Run |
| `smoke.sh` | Post-deploy smoke check |
| `staging.env.example` | Variables for a staging environment |

Cloud deployment (15G) is blocked on the owner's Google Cloud project; see `docs/DEPLOYMENT.md`. A temporary free-tier setup (Render, Neon) is described in `docs/DEPLOYMENT_FREE.md`.
