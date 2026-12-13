# Runbook (15H, 15I)

What to do when something goes wrong in a deployed environment. Commands assume
`ENV=production` (or `staging`), `P=<gcp project>`, `R=asia-south1`.

## First five minutes

1. **Is it up?** `curl https://api.<domain>/health` and `/health/db`. Then Sentry for new
   errors, and `/metrics` (docs/OBSERVABILITY.md) for queue depth, job failures and open
   circuit breakers.
2. **Find the request.** A user's error shows a request id (also the `X-Request-ID` header).
   Logs: `gcloud logging read 'jsonPayload.request_id="<id>"' --project $P --limit 50`.
3. **Stop the bleeding before fixing.** If outreach is misbehaving, pause sending first
   (below); if a release is bad, roll back (below). Fix forward afterwards.

## Stop outreach now

- One workspace: Settings -> Outreach policy -> pause sending (or pause each active campaign).
- Everyone: scale the worker to zero (every send, reply and agent run happens in the worker):
  `gcloud run services update clientos-$ENV-worker --min-instances 0 --max-instances 0 --region $R --project $P`
  Nothing is sent without the worker. Restore with `--min-instances 1 --max-instances 1`.

## Roll back a release

Images are immutable and tagged; a rollback is pointing the services at the previous tag.

1. Find the previous good revision: `gcloud run revisions list --service clientos-$ENV-api --region $R --project $P`.
2. Shift traffic back (API and web), and redeploy the worker with the previous image:
   ```
   gcloud run services update-traffic clientos-$ENV-api --to-revisions <previous-revision>=100 --region $R --project $P
   gcloud run services update-traffic clientos-$ENV-web --to-revisions <previous-revision>=100 --region $R --project $P
   gcloud run deploy clientos-$ENV-worker --image <registry>/clientos-backend:<previous-tag> --region $R --project $P
   ```
   Or re-run the Deploy workflow by hand with the previous tag.
3. **Database:** do not downgrade migrations in production unless the release notes say the
   migration is unsafe for the old code. Migrations are written to be backwards compatible
   (docs/DEPLOYMENT.md), so the old code runs against the new schema. If a downgrade is truly
   needed: take a backup first (below), then
   `docker run --rm -e DATABASE_URL=... clientos-backend:<new-tag> alembic downgrade -1`.
4. Run `infra/deploy/smoke.sh`, and watch Sentry for 15 minutes.

Practised locally on 2026-12-13 with the compose `app` profile: a deliberately broken backend
image (a module missing, so the API exits on start) was deployed with `BACKEND_TAG=v-bad`, the
API went down, and `BACKEND_TAG=v-good docker compose ... up -d api worker --wait` restored it,
healthy, in **8 seconds**. A Cloud Run traffic shift is the same operation on the cloud.

## Provider outage (LLM, SES, WhatsApp)

The circuit breakers (15D) open after 5 consecutive failures; calls then fail fast with
`503 provider_unavailable` and jobs retry later. `/metrics` shows `clientos_circuit_open`. Check
the provider's status page. Nothing needs doing unless the outage is long; drafts wait for
approval and queued sends retry. If SES is suspended, stop outreach (above) and read the SES
console's reason before resuming.

## Bounce spike or complaint alert

Deliverability (9H) pauses campaigns at its own thresholds; the alert (15E) is the warning.
Open Deliverability in the dashboard, look at which list or import the bounces came from, add
bad addresses to suppressions, and only then resume.

## AI budget alert

The workspace reached 80% of `WORKSPACE_DAILY_AI_BUDGET`. Agents stop at 100% until 00:00
UTC. Look at Agent runs for a loop or an unusually large pipeline run before raising the budget.

## Backups and restore (15H)

**What is backed up:**

| What | How | Kept |
|---|---|---|
| Postgres (the record) | Cloud SQL automated daily backups + point-in-time recovery | 14 backups, 7 days of logs |
| Postgres (portable copy) | Nightly `pg_dump` by the Cloud Run job `clientos-$ENV-backup` to `gs://<project>-clientos-$ENV-backups/$ENV/<stamp>/` | 35 days |
| Qdrant | Snapshot of every collection in the same nightly job | 35 days |
| Secrets | Secret Manager versions (never in backups) | until destroyed |

Field encryption keys (`FIELD_ENCRYPTION_KEYS`) are **not** in the backups. A restored
database is unreadable without the keys that were current when it was written: never destroy
an old key version until `make rotate-field-keys` has re-encrypted everything.

**Check last night's backup ran:** `gcloud run jobs executions list --job clientos-$ENV-backup --region $R --project $P --limit 3`.

**Restore after data loss** (someone deleted data, a bad migration):

1. Stop outreach (worker to zero) so nothing acts on bad data.
2. Prefer Cloud SQL point-in-time recovery into a **new** instance, at a time just before the
   incident: `gcloud sql instances clone clientos-$ENV clientos-$ENV-restore --point-in-time '2026-12-13T08:00:00Z' --project $P`.
   Or restore a nightly dump into a scratch database:
   ```
   gcloud storage cp -r gs://<bucket>/$ENV/<stamp> ./restore
   DATABASE_URL=<scratch db url> uv run python -m scripts.restore_drill ./restore/<stamp> --keep
   ```
   (`restore_drill` checks checksums, restores into `<db>_restore_drill`, compares every
   table's row count with the manifest and verifies the audit-log chains.)
3. Check the restored copy, then either copy the lost rows back or point `DATABASE_URL` (the
   `clientos-$ENV-database-url` secret) at the restored instance and redeploy.
4. Qdrant: upload each snapshot (`curl -X POST '<qdrant>/collections/<name>/snapshots/upload?priority=snapshot' -H 'api-key: …' -F snapshot=@<name>.snapshot`),
   or re-index the knowledge base from Postgres (Knowledge -> Re-index), which needs no backup.
5. Resume the worker and run the smoke test.

**Restore drill.** `make restore-drill` seeds a scratch database with a known record set
(a workspace, 40 organizations and contacts, 200 encrypted messages, 40 audit entries), backs
it up with the production script, restores it into another scratch database and checks row
counts, the audit chain and that every message decrypts to what was written. Run it monthly
and against a real nightly dump quarterly; record the time below.

| Date | Source | Rows | Restore time | Total | Result |
|---|---|---|---|---|---|
| 2026-12-13 | `make restore-drill` (local, Postgres 16) | 324 in 50 tables | 0.6 s | 0.7 s (backup 0.3 s) | Passed |
| | Real staging dump | | | | Pending: needs staging (15G) |

Recovery time objective at pilot scale: under 1 hour (dominated by Cloud SQL clone time, a few
minutes for a small instance). Recovery point objective: 5 minutes with point-in-time recovery,
24 hours from the nightly dump alone.

## Rotate a secret

- `JWT_SECRET`: add a new secret version and redeploy; everyone signs in again.
- `FIELD_ENCRYPTION_KEYS`: `make field-key`, put the new key **first** (keep the old ones after
  it), redeploy, run `make rotate-field-keys` against the environment, then drop the old key.
- Provider keys: add the new version, redeploy, revoke the old one at the provider.

## Contacts

| Role | Who | How |
|---|---|---|
| Owner / on call | (fill in) | (fill in) |
| Alert emails | `ALERT_EMAILS` | set per environment |
