# MVP acceptance (14G)

This is the record that signs off the MVP: each success criterion with its evidence, the dry run to
owned mailboxes, the pilot with about ten real organizations, and the cost and defects found.

**Status: not signed off.** The automated evidence below is in place and green. The dry run and the
pilot need real mailboxes, real organizations and real provider keys, so they are run by the owner
and recorded here.

The eight criteria come from the README's MVP scope as the roadmap lists it (section 11: organization
management, research, builder, proposals, email, basic WhatsApp, response classification, human
notifications, basic CRM). The repository README no longer carries that list, so this file is now
where it is defined.

## 1. Success criteria and evidence

| # | Criterion | Automated evidence | Dry run | Pilot |
|---|-----------|--------------------|---------|-------|
| 1 | Organizations can be added, imported and discovered without duplicates. | `tests/db/test_organizations*.py`, `tests/db/test_csv_import_api.py`, `tests/test_duplicates.py`, `tests/test_discovery.py` | | |
| 2 | Research turns an organization's own website into sourced claims and an industry classification, and says when the data is too thin. | `tests/db/test_research_*.py`, `tests/db/test_orchestration.py` (research subgraph), `tests/e2e/test_mvp_flow.py` | | |
| 3 | The builder proposes workflows, inefficiencies, opportunities, a blueprint, an automation design and impact ranges, and the owner approves a proposal that passes the guardrails. | `tests/db/test_builder_*.py`, `tests/db/test_orchestration.py` (builder gates), `tests/e2e/test_mvp_flow.py` | | |
| 4 | Outreach drafts are grounded in research and the approved offer, and nothing is sent without approval and the send policy (consent, suppression, caps, quiet hours, sender health). | `tests/db/test_outreach.py`, `tests/test_dispatch_only_path.py`, `tests/e2e/test_mvp_flow.py::test_without_approval_nothing_is_sent`, `tests/db/test_release_admin.py::test_policy_edits_apply_to_the_send_policy` | | |
| 5 | Email is delivered from an authenticated domain, replies come back into the right conversation, and bounce and complaint rates stay within limits (bounce at most 5%, complaints at most 0.1%: `DELIVERABILITY_*_MAX`). | `tests/db/test_email_*.py`, `tests/e2e/test_mvp_flow.py` (In-Reply-To matching) | | |
| 6 | Basic WhatsApp: templates to opted-in contacts, inbound messages, stop requests and assisted tasks. | `tests/db/test_whatsapp.py`, `tests/test_whatsapp_units.py` | | |
| 7 | Replies are classified; interest, pricing, meeting and demo requests reach the owner in the app and by email with a handover packet, and the AI pauses when the owner takes over. | `tests/db/test_conversations.py`, `tests/db/test_intervention.py`, `tests/db/test_orchestration_conversation.py`, `tests/e2e/test_mvp_flow.py` | | |
| 8 | Basic CRM: lead stages, the lead timeline, the communication history and the overview numbers agree. | `tests/db/test_leads*.py`, `tests/db/test_release_admin.py::test_overview_numbers_match_the_database`, `tests/e2e/test_mvp_flow.py` | | |

Cross-cutting, required for sign-off:

| Requirement | Evidence |
|-------------|----------|
| A workspace never sees or changes another's data | `tests/security/test_tenant_isolation.py` (every route with a path parameter, every method, as a second workspace) |
| No secrets in git, in API responses or in logs | gitleaks job in CI (`.gitleaks.toml`), `tests/db/test_release_admin.py::test_integration_status_never_includes_secrets` |
| Dependencies without known high-severity issues | `pip-audit` and `npm audit --omit=dev --audit-level=high` in CI |
| Sign-in guessing is limited; oversized bodies refused; CORS limited to the app | `tests/security/test_request_limits.py` |
| The browser journey works | `frontend/e2e/mvp.spec.ts` (section 4) |

## 2. Before the dry run

- [ ] `make check` green on the release commit; CI green (including the secret scan and the audits).
- [ ] Production-like `.env`: real `LLM_PROVIDER`, `SEARCH_PROVIDER`, email provider (SES) and
      `NOTIFY_EMAIL_PROVIDER`; `ALLOWED_RECIPIENTS` set to the owned test domain or addresses only.
- [ ] Settings → Integrations: every integration you use shows **Configured** and its **Test** passes;
      **Send me a test email** arrives.
- [ ] Settings → Email authentication: SPF, DKIM and DMARC pass for the sending domain.
- [ ] Settings → Send policy: daily cap low (for example 10), quiet hours set, time zone correct.
- [ ] Agent Management: every built agent **On**, model tiers as intended; the daily AI budget
      (`WORKSPACE_DAILY_AI_BUDGET`) set.

## 3. Dry run to owned mailboxes

Use two or three organizations whose contact addresses are mailboxes you own (on the allowed list).

- [ ] Add each organization with its website and one contact (owned address).
- [ ] Start a pipeline run from the organization's Overview; answer each review in Agent runs.
- [ ] Check the research claims against the website (no invented facts; thin data flagged).
- [ ] Approve a proposal only after reading it; guardrail findings resolved or overridden with reasons.
- [ ] Create a campaign, approve the first message, let the run send it.
- [ ] The email arrives in the owned mailbox, from the authenticated domain, with the unsubscribe line.
- [ ] Reply "Interested, tell me more" from the mailbox: the conversation shows the reply, the lead
      moves to Interested, an intervention opens, the owner gets the in-app and email notification.
- [ ] Reply "Please stop": the contact is suppressed, the lead declines, no further sends.
- [ ] Turn an agent off in Agent Management and start a run: it stops with the "turned off" message.
- [ ] Overview numbers match what you did.

| Date | Organizations | Messages sent | Delivered | Bounced | Complaints | AI cost (USD) | Notes |
|------|---------------|---------------|-----------|---------|------------|---------------|-------|
| | | | | | | | |

## 4. Browser check (14E, before each release)

Runs `frontend/e2e/mvp.spec.ts` against a stack with its own database, so development data is not
touched. With fake providers it covers sign-in protection, the overview, adding an organization,
starting its pipeline run and finding it in Agent runs, the settings (a passing database test and the
send policy) and the 13 agents. The model-driven steps (research to send to reply) are covered
offline by `backend/tests/e2e/test_mvp_flow.py`; with real providers set `E2E_FULL=1` to follow the run
to its first review.

```bash
# 1. A separate database and an owner account (uses the dev Postgres on 5434)
cd backend
export DATABASE_URL=postgresql+asyncpg://clientos:<password>@localhost:5434/clientos_e2e
export REDIS_URL=redis://127.0.0.1:6379/5 LLM_PROVIDER=fake SEARCH_PROVIDER=fake \
       DISCOVERY_PROVIDER=fake EMBEDDING_PROVIDER=fake CORS_ORIGINS=http://localhost:3100
createdb -h localhost -p 5434 -U clientos clientos_e2e   # or any Postgres client
uv run alembic upgrade head
make create-user        # from the repository root, with the same environment

# 2. The API and the worker (two terminals, same environment)
uv run uvicorn app.main:create_app --factory --port 8010
uv run python -m scripts.run_worker

# 3. The dashboard
cd ../frontend
NEXT_PUBLIC_API_URL=http://127.0.0.1:8010 npx next build
NEXT_PUBLIC_API_URL=http://127.0.0.1:8010 npx next start -p 3100

# 4. The browser test (E2E_CHANNEL=chrome uses the installed Chrome)
npx playwright install chromium   # once
E2E_BASE_URL=http://localhost:3100 E2E_EMAIL=<owner> E2E_PASSWORD=<password> make -C .. e2e-ui
```

Last run: 2026-12-12, 2 passed (Chrome 143, fake providers).

## 5. Pilot (about 10 organizations, everything approved by hand)

- [ ] Pick about ten organizations from one industry pack, with public contact addresses.
- [ ] Keep autonomy at **Draft only**; read and approve every message yourself.
- [ ] Daily cap at most 10 for the first week; watch Overview → bounce and complaint rates daily.
- [ ] Stop at once (pause the campaign) if bounces pass 5% or any complaint arrives.
- [ ] Record every defect below and copy it into `docs/IMPLEMENTATION_TRACKER.md` (change log, or a new
      subphase if it needs one).

### Cost per organization

From Agent runs (each run's cost) and Agent Management (cost per agent, last 7 days).

| Organization | Research (USD) | Builder (USD) | Outreach and replies (USD) | Total (USD) | Pipeline runs |
|--------------|----------------|---------------|-----------------------------|-------------|---------------|
| | | | | | |

### Results

| Criterion | Met? | Evidence (screens, counts, run ids) |
|-----------|------|-------------------------------------|
| 1-8 | | |

Bounce rate: ____ (limit 5%) · Complaint rate: ____ (limit 0.1%) · Replies: ____ · Interested: ____ · Demos: ____

### Defects

| # | Found | Area | Description | Severity | Tracker entry | Status |
|---|-------|------|-------------|----------|---------------|--------|
| | | | | | | |

## 6. Known gaps going into the pilot

- The browser test follows the journey up to the pipeline run with fake providers; the draft approval,
  reply and intervention screens are covered by the backend end-to-end test, not in the browser.
- The tenant isolation test uses random ids (still checked: 404, no data) for six parameters the MVP
  flow does not create a record for: unmatched email rows, discovery runs, merges, assisted tasks and
  WhatsApp templates.
- Login attempt counts are kept in memory per API process (one process in the MVP).
- Autonomy above **Draft only** is not available (post-MVP).

## 7. Sign-off

| Role | Name | Date | Decision |
|------|------|------|----------|
| Owner | | | |
