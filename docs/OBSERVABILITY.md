# Observability (15E)

How to tell that ClientOS is healthy, and how you hear when it is not.

## Logs

- One line per event on stdout. Set `LOG_JSON=true` in deployed environments for JSON lines
  (`timestamp`, `level`, `logger`, `message`, plus fields such as `request_id`, `job_id`).
- **Access log:** logger `app.access`, one line per request with `method`, `route` (the route
  template, never the raw path), `status`, `duration_ms` and `request_id`. 5xx lines are
  warnings.
- **Request ids:** every response carries `X-Request-ID`; every log line written while serving
  it carries the same `request_id`, and so does the error body. Search the logs for the id a
  user reports.
- **Redaction:** email addresses and phone numbers are masked and message bodies never logged
  (see docs/SECURITY.md, 15C).

## Error tracking (Sentry, free tier)

1. Create a free Sentry account and a Python project; copy its DSN.
2. Set `SENTRY_DSN` for the API and the worker (same value). `GIT_SHA` becomes the release and
   `APP_ENV` the environment.
3. Check it: force an error in staging (for example call a route with a database that is
   down) and find the event in Sentry tagged with the `request_id`.

What is sent: unhandled API errors (the 500s, tagged `request_id` and `path`) and jobs that
failed for good (tagged `job_type`, `job_id`). Handled errors (4xx), provider outages (503) and
jobs that will retry are not sent. Events are scrubbed before they leave the process: no request
bodies, cookies, query strings or auth headers, no local variables, and email addresses and phone
numbers in messages are masked. Without `SENTRY_DSN` nothing is sent.

## Metrics: `GET /metrics`

Prometheus text format. Set `METRICS_TOKEN` and scrape with
`Authorization: Bearer <token>`. In production `/metrics` answers 404 until a token is set;
locally it is open.

| Metric | Meaning |
|---|---|
| `clientos_queue_depth{source="jobs"}` | Jobs waiting to run (database) |
| `clientos_queue_depth{source="arq"}` | Entries in the ARQ Redis queue |
| `clientos_jobs_running` | Jobs running now |
| `clientos_oldest_queued_job_seconds` | Age of the oldest waiting job (a stuck worker shows here) |
| `clientos_job_failures{window="1h"\|"24h"}` | Jobs that failed for good |
| `clientos_ai_cost_usd_today{workspace=...}` | AI spend since 00:00 UTC, total and per workspace |
| `clientos_ai_calls_today` | Agent executions today |
| `clientos_emails_24h{outcome="sent"\|"bounced"}` | Outbound email in the last 24 hours |
| `clientos_open_interventions` | Escalations waiting for a person |
| `clientos_circuit_open{breaker=...}` | 1 while a provider's circuit breaker is open (this process) |
| `clientos_http_requests_total{method,status}` | Requests served by this process |

Quick check: `curl -s -H "Authorization: Bearer $METRICS_TOKEN" https://api.example/metrics`.

## Alerts

The worker checks every 15 minutes (`app/services/alerts.py`):

| Alert | Fires when | Setting |
|---|---|---|
| Bounce spike | A workspace's 24-hour email bounce rate is above the limit, with at least the minimum sent | `ALERT_BOUNCE_RATE` (0.05), `ALERT_BOUNCE_MIN_SENT` (20) |
| Budget burn | A workspace's AI spend today reaches a share of its daily budget | `ALERT_BUDGET_FRACTION` (0.8) of `WORKSPACE_DAILY_AI_BUDGET` |
| Job failures | More jobs failed for good in the last hour than the limit (system wide) | `ALERT_JOB_FAILURES_PER_HOUR` (10) |

Each alert is sent once a day (per workspace): as a high-urgency in-app notification (so also
emailed) to the workspace's owners and admins, and by email to every address in
`ALERT_EMAILS` (comma-separated; the operators). **Alert contacts:** set `ALERT_EMAILS` in each
deployed environment; owners and admins of each workspace receive their workspace's alerts
automatically.

Deliverability (9H) separately pauses campaigns when bounce or complaint rates pass its own
limits; the alert is the early warning.
