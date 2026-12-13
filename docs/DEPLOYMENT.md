# Deployment (15F, 15G)

ClientOS ships as two container images built from this repository and deployed by
`.github/workflows/deploy.yml` when a version tag is pushed.

| Image | Built from | Roles |
|---|---|---|
| `clientos-backend` | `backend/Dockerfile` | `api` (uvicorn), `worker` (ARQ), `migrate` (Alembic), `backup` (15H) |
| `clientos-frontend` | `frontend/Dockerfile` | Next.js standalone server on :3000 |

Configuration is environment variables only; the images hold no `.env` and no secrets.

## Run the images locally (15F)

```
make infra-up        # Postgres, Redis, Mailpit, Qdrant
make images          # builds clientos-backend:local and clientos-frontend:local, prints sizes
make app-up          # migrate, then API on :8001, worker, UI on :3001
make app-down
```

The compose profile `app` (infra/docker-compose.yml) uses development values only.

## Release (CI/CD)

1. Merge to `main` with CI green.
2. Tag: `git tag v1.4.0 && git push origin v1.4.0`.
3. `deploy.yml` builds both images, pushes them to GHCR as `:v1.4.0` and `:sha-<commit>`,
   smoke-tests that they start, runs **migrations as their own job** (`migrate` role), then
   deploys to the `staging` GitHub environment and runs `infra/deploy/smoke.sh`.
4. Production: run the workflow by hand (Actions -> Deploy -> Run workflow, environment
   `production`) with the same tag. The `production` environment should require a reviewer.

Migrations must be backwards compatible with the previous release (add columns nullable or with
defaults; drop in a later release), because migrations run before the new code is live and a
rollback (docs/RUNBOOK.md) runs the old code against the new schema.

## Cloud (15G): Google Cloud Run

Chosen for scale-to-zero pricing and a Mumbai region (`asia-south1`), near Indian users.

| Piece | Service |
|---|---|
| API, frontend | Cloud Run services (scale to zero) |
| Worker | Cloud Run service, 1 always-allocated instance (cron jobs must run once) |
| Postgres 16 | Cloud SQL, automated backups and point-in-time recovery |
| Redis | Upstash Redis (free tier, TLS) |
| Vector store | Qdrant Cloud (free 1 GB cluster) |
| Secrets | Secret Manager, mounted as environment variables |
| Backups | Cloud Storage bucket, 35-day lifecycle (15H) |
| Errors | Sentry (free tier) |

### First-time setup (staging first, then repeat for production)

1. Create a Google Cloud project with billing and install `gcloud`.
2. Read, then run:
   `ENVIRONMENT=staging GCP_PROJECT=<id> GITHUB_REPO=<owner/repo> infra/deploy/provision.sh`.
   It enables APIs and creates Artifact Registry, Cloud SQL, the backup bucket, empty secrets,
   least-privilege service accounts and keyless GitHub sign-in.
3. Create an Upstash Redis database (region Mumbai) and a Qdrant Cloud cluster; put their
   URL and key in the secrets `clientos-staging-redis-url` and `clientos-staging-qdrant-api-key`.
4. Fill the other secrets (`gcloud secrets versions add NAME --data-file=-`): Groq key, SES
   credentials (an IAM user allowed only `ses:SendEmail`), WhatsApp token and app secret,
   Sentry DSN, metrics token. `jwt-secret` and `field-encryption-keys` were generated.
5. Copy `infra/deploy/staging.env.example` to `infra/deploy/staging.env` and set the
   non-secret values.
6. In GitHub: create the `staging` environment, add the variables printed by `provision.sh`
   and the secret `DATABASE_URL` for the migrate job (Cloud SQL public IP with authorised
   networks off and the Cloud SQL Auth Proxy, or a private runner; see Cloud SQL docs).
7. Push a tag. When the services are up, map the domains
   (`gcloud beta run domain-mappings create --service clientos-staging-web --domain app.staging.example.com`,
   and `api.` for the API); Cloud Run issues TLS certificates.
8. Point the sending domain DNS (SPF, DKIM, DMARC) as in docs/EMAIL_SETUP.md (9F), and set
   the SES and WhatsApp webhooks to the API domain.
9. Run `API_BASE=... WEB_BASE=... SMOKE_EMAIL=... SMOKE_PASSWORD=... infra/deploy/smoke.sh`.

Production repeats steps 2 to 9 with `ENVIRONMENT=production`.

### Status

The configuration above is written and syntax-checked, but **not yet run against a real
Google Cloud project** (it needs the owner's account and billing). 15G stays Blocked until
staging is provisioned and the smoke test passes there.
