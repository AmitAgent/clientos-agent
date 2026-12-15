# Production readiness checklist (15I)

Go / no-go for the first production rollout. Every item has evidence; items that need the real
cloud account or the owner are marked **Open**, and the open risks at the end must be accepted
in writing (signed below) before go-live.

Reviewed: 2026-12-13 (on branch `feat/14-release`, before cloud provisioning).

## Security

| # | Item | Status | Evidence |
|---|---|---|---|
| S1 | Every API route requires a permission; roles owner/admin/sales/viewer | Done | `tests/security/test_permissions.py` (matrix covers every route; each role refused outside its set); docs/SECURITY.md matrix |
| S2 | Tenant isolation across workspaces | Done | `tests/security/test_tenant_isolation.py` |
| S3 | Sensitive actions audited in an append-only, hash-chained log | Done | `tests/security/test_audit_log.py` (DB refuses UPDATE/DELETE; tampering detected) |
| S4 | Message bodies encrypted at rest; key rotation | Done | `tests/security/test_privacy.py`; restore drill checks bodies decrypt after restore |
| S5 | No personal data or message bodies in logs or error reports | Done | `tests/security/test_log_redaction.py`; `tests/db/test_observability.py` (Sentry event scrubbed) |
| S6 | Contact export and erasure (DPDP) | Done | `tests/security/test_privacy.py` |
| S7 | Rate limiting and body size limits | Done | `tests/test_resilience.py` |
| S8 | Secrets only in Secret Manager; production refuses weak/missing secrets | Done (config) | `tests/test_web_safety.py`; infra/deploy/provision.sh |
| S9 | Dependency audit and secret scan in CI | Done | `.github/workflows/ci.yml` (pip-audit, npm audit, gitleaks) |
| S10 | Containers run as non-root, no secrets baked in | Done | `docker exec clientos-api id -un` -> `app`; `.dockerignore` excludes `.env` |
| S11 | Privacy notice reviewed by counsel | **Open** | docs/PRIVACY_NOTICE.md is a DRAFT (LEGAL-1) |

## Reliability

| # | Item | Status | Evidence |
|---|---|---|---|
| R1 | Provider outages fail fast (circuit breakers) and jobs retry | Done | `tests/test_resilience.py`, `tests/db/test_jobs.py::test_provider_outage_opens_breaker_and_jobs_retry` |
| R2 | Every error has a stable code and a request id | Done | `tests/test_resilience.py`, `tests/test_errors.py` |
| R3 | Error tracking, metrics, alerts | Done (code) | `tests/db/test_observability.py`; docs/OBSERVABILITY.md. Sentry DSN and ALERT_EMAILS still to set per environment |
| R4 | Load smoke on key endpoints | Done (local) | 2026-12-13, local API (1 uvicorn worker, rate limit off, near-empty workspace), 10 concurrent callers for 20 s: **11,317 requests, 563/s, p50 16 ms, p95 35 ms, 0 errors**; slowest `/overview` p95 62 ms. Repeat on staging with realistic data: **Open** |
| R5 | Migrations reversible | Done | CI runs upgrade, downgrade base, upgrade |
| R6 | Rollback practised | Done (local) | docs/RUNBOOK.md: bad image -> previous image in 8 s |
| R7 | Backups and a tested restore | Done (local) | `make restore-drill`: 324 rows / 50 tables restored, audit chain and encrypted bodies verified, 0.7 s; `tests/test_backup.py`. Drill on a real staging dump: **Open** |

## Deployability

| # | Item | Status | Evidence |
|---|---|---|---|
| D1 | Reproducible images | Done | `make images`: backend **1.78 GB** (includes Chromium for PDF export; `--build-arg WITH_CHROMIUM=false` for a smaller image), frontend **464 MB** (uncompressed sizes reported by Docker on 2026-12-13) |
| D2 | Images run against compose | Done | `make app-up`: migrate, API, worker, web healthy; sign-in through the UI proxy and `/workspaces/current` answered 200; `backup` role wrote a dump |
| D3 | Deploy pipeline on tag with migrations as a separate job | Done (written) | `.github/workflows/deploy.yml`. First run on GitHub: **Open** |
| D4 | Staging and production provisioned, TLS, domains | **Open** | Needs the owner's Google Cloud project (docs/DEPLOYMENT.md) |
| D5 | Sending domain DNS (SPF/DKIM/DMARC) | **Open** | docs/EMAIL_SETUP.md (9F); needs the domain |
| D6 | Monthly cost estimate | Done | docs/COSTS.md (~$60–85 fixed for production at pilot scale, before usage) |

## Operations

| # | Item | Status | Evidence |
|---|---|---|---|
| O1 | Runbook | Done | docs/RUNBOOK.md |
| O2 | On-call owner and alert contacts named | **Open** | RUNBOOK contacts table; `ALERT_EMAILS` |
| O3 | Pilot acceptance (MVP) | See docs/MVP_ACCEPTANCE.md | Partial items there need real provider runs |

## Open risks (to accept in writing)

1. **Not yet run on the cloud.** D3, D4, D5, the staging load smoke (R4) and a restore from a
   real dump (R7) can only be evidenced after staging exists. Mitigation: staging first, then
   rerun this checklist; production repeats the same scripted steps.
2. **Single worker instance.** Cron jobs and sends run in one worker; if it is down, nothing
   is sent (fails safe) until Cloud Run restarts it. Alerts fire on job failures.
3. **Legal review pending** for the privacy notice and outreach consent rules (LEGAL-1).
4. **Load numbers are local** with little data; real latency on Cloud SQL f1-micro will be
   higher. Mitigation: rerun `scripts.load_smoke` on staging, upgrade the DB tier if p95 > 500 ms.

## Decision

| | Name | Date | Decision |
|---|---|---|---|
| Owner | | | Go / No-go |

**Current recommendation: no-go for production until the Open items in D3–D5, R4 (staging)
and R7 (staging) have evidence.** Everything that can be shown without the cloud account is
done.
