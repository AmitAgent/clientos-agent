# Monthly cost estimate (15G)

Estimates for **one staging and one production environment at pilot scale** (a handful of
workspaces, a few thousand emails and a few hundred AI-drafted messages a month). Prices are
from the providers' public pricing as understood in late 2026 and **must be checked on their
pricing pages before committing**; usage-based items scale with use.

| Item | Production | Staging | Notes |
|---|---|---|---|
| Cloud Run: API + frontend | ~$0–5 | ~$0 | Scale to zero; within the free tier at pilot traffic |
| Cloud Run: worker (1 always-on instance, 1 vCPU, 1 GiB) | ~$45–60 | ~$45–60 | Largest fixed cost. Staging can run `--min-instances 0` and be started on demand |
| Cloud SQL Postgres (db-f1-micro, 10 GB SSD, backups) | ~$10–15 | ~$10–15 | Move to db-g1-small when connections or CPU run short |
| Upstash Redis | $0 | $0 | Free tier; pay-as-you-go beyond it |
| Qdrant Cloud | $0 | $0 | Free 1 GB cluster |
| Cloud Storage (backups) | <$1 | <$1 | 35 days of nightly dumps |
| Secret Manager, Scheduler, Artifact Registry | ~$1–2 | ~$1 | |
| Sentry | $0 | (shared) | Free developer tier |
| Amazon SES | ~$0.10 per 1,000 emails | ~$0 | |
| Groq LLM | usage | usage | Capped per workspace by `WORKSPACE_DAILY_AI_BUDGET` (default $1/day) |
| WhatsApp Cloud API | per conversation | ~$0 | Meta's per-conversation pricing for India |
| Domain | ~$1 | (shared) | |
| **Fixed total** | **~$60–85** | **~$55–80** | Before AI, email and WhatsApp usage |

Ways to cut it at pilot scale: run the staging worker only when testing (`min-instances 0`),
or run the worker and crons in the API service while traffic is tiny (one service instead of
two), accepting that crons then need `min-instances 1` on the API.

Recorded actual costs (fill in from the billing console monthly):

| Month | Production | Staging | Notes |
|---|---|---|---|
| | | | |
