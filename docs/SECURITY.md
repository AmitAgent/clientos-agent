# ClientOS AI — Security

How the application controls access and protects data. Post-MVP security work is Phase 15 of
`docs/IMPLEMENTATION_ROADMAP.md`; earlier hardening (login limits, body size cap, tenant
isolation suite) is 14F.

## Tenancy

Every business table carries `workspace_id`; every query goes through
`app/services/tenancy.py` (`scoped_select`, `get_scoped`). A record of another workspace is a
404, never a 403, so ids do not leak. `tests/security/test_tenant_isolation.py` calls every route
with another workspace's ids.

## Roles and permissions (15A)

Each workspace member has one role: **owner**, **admin**, **sales** or **viewer**
(`workspace_members.role`). A role grants a set of permissions, and every authenticated API route
needs exactly one permission.

- **Where it is enforced:** `app/core/permissions.py`. Each router has the `require_permission`
  dependency; it looks up the matched route in `ROUTES` and answers
  `403 permission_denied` when the caller's role lacks the permission. A route missing from the
  table is refused (fail closed).
- **Tests:** `tests/security/test_permissions.py` checks that the table lists every route exactly
  once, that every route outside a role answers 403 for that role, that with every permission
  removed every route answers 403 (none skips the check), and that this document matches the
  code.
- **Member rules:** only an owner may grant, change or remove the owner role; a workspace always
  keeps one owner. Owners and admins add existing users (`make create-user` creates the account)
  under Settings → Access.
- **UI:** the dashboard loads the caller's role and permissions from `GET /workspaces/current`
  and hides actions the role cannot take (`useCan`, `<Can>` in `frontend/src/lib/permissions.tsx`).
  Hiding is a convenience; the server decides.
- **Migration:** existing members became owners (before roles, each workspace had one owner).

## Audit log (15B)

Sensitive actions are recorded in `audit_logs` (`app/services/audit.py`), in the same transaction
as the action, with who acted, their role, the target, details and the request id.

| Action | Written by |
|---|---|
| `draft.approve` | `POST /drafts/{id}/approve`, and once per draft in `POST /drafts/approve` |
| `campaign.status` | `POST /campaigns/{id}/status` (activate, pause, resume, complete, archive) |
| `proposal.status`, `proposal.override` | proposal approval and guardrail overrides |
| `impact.override` | `PUT /organizations/{id}/builder/impact/overrides` |
| `agent.update`, `policy.update` | agent settings and the send policy |
| `suppression.remove` | `POST /suppressions/{id}/remove` |
| `proposal.export`, `contact.export` | proposal and personal data exports |
| `contact.erase`, `retention.purge` | erasure requests and retention jobs (15C) |
| `member.add`, `member.role_change`, `member.remove` | Settings → Access |

- **Tamper evidence:** entries form a per-workspace SHA-256 hash chain (each stores the previous
  entry's hash). `GET /audit-logs/verify` recomputes it; Settings shows "Chain intact" or where
  it breaks.
- **Append only:** no API route changes or deletes an entry, and a database trigger
  (`audit_logs_append_only`) refuses `UPDATE` always and `DELETE` except from the retention
  purge. A workspace with audit entries therefore cannot be deleted by cascade.
- **Who can read it:** owners only (`audit.view`), under Settings → Audit log.
- **Retention:** `AUDIT_RETENTION_DAYS` (default 730, two years). The worker purges older entries
  nightly at 02:15; the chain stays verifiable from the oldest remaining entry.

## Data protection and privacy (15C)

- **Field encryption** (`app/core/crypto.py`): message bodies (`communication_logs.body`,
  `unmatched_emails.body`, `unmatched_whatsapp.body`) are stored with Fernet under
  `FIELD_ENCRYPTION_KEYS` (comma-separated; the first encrypts, all decrypt). Production refuses
  to start without keys. `make field-key` prints a new key. **Rotation:** put the new key first,
  keep the old ones, run `make rotate-field-keys`, then remove the old keys. Encrypted columns
  cannot be searched in SQL. Rows written before encryption read as plaintext until rotated.
- **Export and erasure** (`app/services/privacy.py`, owners and admins, `privacy.manage`):
  `GET /organizations/{org}/contacts/{id}/export` downloads everything held about a contact;
  `POST .../erase` blanks the contact's name, role, email and phone and replaces message
  bodies, drafts, conversation summaries and memory, classification evidence, demo notes and
  handover packets with `[erased]`. **Suppression entries are kept**, and the email and phone
  are suppressed (source `erasure`) if they were not already. Both are audited. An erased
  contact cannot be edited back.
- **Retention:** contacts of organizations whose lead has been Rejected or Do not contact for
  `DECLINED_RETENTION_DAYS` (default 180) are erased by the worker nightly at 02:45, with one
  `retention.purge` audit entry per organization.
- **Log redaction** (`app/core/logging.py`): every log record passes `RedactingFilter`, which
  masks email addresses (`r***@domain`) and phone numbers in messages, exceptions and extras,
  and replaces extras named like content or secrets (`body`, `text`, `subject`, `token`...).
  `tests/security/test_log_redaction.py` runs the whole MVP flow at DEBUG and checks that no
  message body or contact address reaches the logs.
- **Privacy notice:** `docs/PRIVACY_NOTICE.md` is a draft. **Open item LEGAL-1:** legal review
  against India's DPDP Act before it is used.

## Rate limits, request ids and resilience (15D)

- **Rate limits** (`app/core/ratelimit.py`): a one-minute window per signed-in user (or client
  address), counted in Redis so all API processes share it. Buckets: `RATE_LIMIT_PER_MINUTE`
  (600, default), `RATE_LIMIT_EXPENSIVE_PER_MINUTE` (30: research, builder stages, draft
  generation, discovery, pipeline runs, imports, knowledge uploads and search, test emails) and
  `RATE_LIMIT_WEBHOOK_PER_MINUTE` (1200, per address). Past a limit: `429 rate_limited` with
  `Retry-After` and `X-RateLimit-*`. Health checks are exempt. If Redis is down requests pass
  (logged). `RATE_LIMIT_ENABLED=false` turns limits off. Failed sign-ins keep their own limit
  (14F).
- **Request ids** (`app/core/request_context.py`): every response has `X-Request-ID` (an
  incoming id of 8-64 safe characters is kept, otherwise a new one); every log line written
  while serving the request carries it, and every error body includes it.
- **Circuit breakers** (`app/core/circuit.py`): the LLM client, email providers and WhatsApp
  senders are wrapped where they are built. After `CIRCUIT_FAILURE_THRESHOLD` (5) temporary
  failures in a row the breaker opens for `CIRCUIT_RESET_SECONDS` (60): calls fail at once with
  the provider's temporary error, jobs go back to the queue and retry with backoff, and API calls
  answer `503 provider_unavailable`. Then one trial call decides. Permanent failures (a rejected
  address) do not count. Breakers are per process.
- **Errors** (`app/core/errors.py`): one envelope,
  `{"error": {"code", "message", "request_id"}}`, from every path including middleware (413,
  429) and unhandled exceptions (500 without details). Codes are `snake_case` (a test checks
  every `AppError` in the code); the catalog is in the module docstring.

## Permission matrix (15A)

To regenerate the matrix below after changing `app/core/permissions.py`:

```bash
cd backend && uv run python -m scripts.permission_matrix
```

<!-- permission-matrix:start -->

### Roles

| Permission | owner | admin | sales | viewer |
|---|---|---|---|---|
| `view` | yes | yes | yes | yes |
| `records.edit` | yes | yes | yes | - |
| `outreach.edit` | yes | yes | yes | - |
| `outreach.approve` | yes | yes | yes | - |
| `suppression.add` | yes | yes | yes | - |
| `suppression.remove` | yes | yes | - | - |
| `interventions.handle` | yes | yes | yes | - |
| `pipeline.run` | yes | yes | yes | - |
| `knowledge.manage` | yes | yes | - | - |
| `settings.manage` | yes | yes | - | - |
| `members.manage` | yes | yes | - | - |
| `privacy.manage` | yes | yes | - | - |
| `audit.view` | yes | - | - | - |
| `billing.view` | yes | yes | yes | - |
| `billing.manage` | yes | yes | - | - |

### Routes by permission

**`view`** (108)

- `GET /agent-executions`
- `GET /agents`
- `GET /analytics/campaigns`
- `GET /analytics/costs`
- `GET /analytics/export`
- `GET /analytics/quality`
- `GET /calls`
- `GET /calls/{call_id}`
- `GET /campaigns`
- `GET /campaigns/{campaign_id}`
- `GET /campaigns/{campaign_id}/targets`
- `POST /campaigns/{campaign_id}/targets/preview`
- `GET /channels`
- `GET /claims`
- `GET /clients`
- `GET /clients/{client_id}`
- `GET /clients/{client_id}/case-study`
- `GET /clients/{client_id}/feedback`
- `GET /clients/{client_id}/onboarding`
- `GET /clients/{client_id}/timeline`
- `GET /communications/inbound`
- `GET /communications/unmatched`
- `GET /conversations`
- `GET /conversations/{conversation_id}`
- `GET /deliverability`
- `GET /demos`
- `GET /demos/{demo_id}/ics`
- `GET /discovery/runs`
- `GET /discovery/runs/{run_id}`
- `GET /drafts`
- `GET /drafts/{draft_id}`
- `GET /drafts/{draft_id}/decisions`
- `GET /drafts/{draft_id}/history`
- `POST /imports/preview`
- `GET /imports/template`
- `GET /imports/{job_id}/errors`
- `GET /industry-packs`
- `GET /industry-packs/{industry}`
- `GET /interventions`
- `GET /interventions/counts`
- `GET /interventions/{intervention_id}`
- `GET /interventions/{intervention_id}/packets`
- `GET /jobs/{job_id}`
- `GET /knowledge/config`
- `GET /knowledge/documents`
- `GET /knowledge/documents/{document_id}`
- `POST /knowledge/search`
- `GET /leads`
- `GET /leads/owners`
- `GET /leads/stages`
- `GET /leads/{lead_id}`
- `GET /leads/{lead_id}/activities`
- `GET /notification-preferences`
- `PUT /notification-preferences`
- `GET /notifications`
- `POST /notifications/read-all`
- `POST /notifications/{notification_id}/read`
- `GET /organizations`
- `POST /organizations/check-duplicates`
- `GET /organizations/{org_id}`
- `GET /organizations/{org_id}/builder`
- `GET /organizations/{org_id}/builder/automation`
- `GET /organizations/{org_id}/builder/blueprint`
- `GET /organizations/{org_id}/builder/blueprints`
- `GET /organizations/{org_id}/builder/impact`
- `GET /organizations/{org_id}/builder/inefficiencies`
- `GET /organizations/{org_id}/builder/opportunities`
- `GET /organizations/{org_id}/builder/proposals`
- `GET /organizations/{org_id}/builder/runs`
- `GET /organizations/{org_id}/builder/runs/{run_id}`
- `GET /organizations/{org_id}/communications`
- `GET /organizations/{org_id}/contacts`
- `GET /organizations/{org_id}/contacts/{contact_id}`
- `GET /organizations/{org_id}/duplicates`
- `GET /organizations/{org_id}/lead`
- `GET /organizations/{org_id}/merges`
- `GET /organizations/{org_id}/research`
- `GET /organizations/{org_id}/research/claims`
- `GET /organizations/{org_id}/research/needs-confirmation`
- `GET /organizations/{org_id}/research/runs`
- `GET /organizations/{org_id}/research/runs/{run_id}`
- `GET /organizations/{org_id}/visit-brief`
- `GET /organizations/{org_id}/workflows`
- `GET /organizations/{org_id}/workflows/{workflow_id}`
- `GET /organizations/{org_id}/workflows/{workflow_id}/history`
- `GET /overview`
- `GET /pipeline/runs`
- `GET /pipeline/runs/{run_id}`
- `GET /projects`
- `GET /projects/{project_id}`
- `GET /proposals/{proposal_id}`
- `GET /proposals/{proposal_id}/export`
- `POST /realtime/ticket`
- `GET /settings/email-auth`
- `GET /settings/integrations`
- `GET /settings/policy`
- `GET /sms/templates`
- `GET /support/renewals`
- `GET /support/tickets`
- `GET /suppressions`
- `POST /suppressions/check`
- `GET /suppressions/{suppression_id}`
- `GET /tasks`
- `GET /whatsapp/templates`
- `GET /whatsapp/unmatched`
- `GET /whatsapp/variables`
- `GET /workspaces/current`
- `GET /workspaces/current/members`

**`records.edit`** (51)

- `PATCH /claims/{claim_id}`
- `PATCH /clients/{client_id}`
- `POST /clients/{client_id}/feedback`
- `PATCH /clients/{client_id}/feedback/{feedback_id}`
- `POST /clients/{client_id}/history`
- `PATCH /clients/{client_id}/onboarding`
- `POST /clients/{client_id}/onboarding`
- `POST /clients/{client_id}/projects`
- `POST /clients/{client_id}/renewals`
- `POST /clients/{client_id}/revert`
- `POST /clients/{client_id}/summary`
- `POST /clients/{client_id}/tickets`
- `PATCH /demos/{demo_id}`
- `POST /discovery/runs`
- `POST /imports/commit`
- `POST /leads`
- `PATCH /leads/{lead_id}`
- `POST /leads/{lead_id}/convert`
- `POST /leads/{lead_id}/notes`
- `POST /leads/{lead_id}/stage`
- `POST /organizations`
- `POST /organizations/merges/{merge_id}/revert`
- `DELETE /organizations/{org_id}`
- `PATCH /organizations/{org_id}`
- `POST /organizations/{org_id}/archive`
- `PUT /organizations/{org_id}/builder/impact/overrides`
- `PUT /organizations/{org_id}/builder/opportunities/order`
- `POST /organizations/{org_id}/builder/opportunities/rescore`
- `PATCH /organizations/{org_id}/builder/opportunities/{opportunity_id}`
- `POST /organizations/{org_id}/builder/{stage}`
- `POST /organizations/{org_id}/contacts`
- `DELETE /organizations/{org_id}/contacts/{contact_id}`
- `PATCH /organizations/{org_id}/contacts/{contact_id}`
- `PUT /organizations/{org_id}/contacts/{contact_id}/dnd`
- `POST /organizations/{org_id}/contacts/{contact_id}/validate-email`
- `POST /organizations/{org_id}/merge`
- `POST /organizations/{org_id}/research`
- `PATCH /organizations/{org_id}/research/claims/{claim_id}`
- `POST /organizations/{org_id}/unarchive`
- `POST /organizations/{org_id}/workflows`
- `PATCH /organizations/{org_id}/workflows/{workflow_id}`
- `POST /organizations/{organization_id}/demos`
- `PATCH /projects/{project_id}`
- `POST /projects/{project_id}/milestones`
- `PATCH /projects/{project_id}/milestones/{milestone_id}`
- `POST /projects/{project_id}/requirements`
- `PATCH /projects/{project_id}/requirements/{requirement_id}`
- `PATCH /proposals/{proposal_id}`
- `POST /proposals/{proposal_id}/overrides`
- `PATCH /support/renewals/{renewal_id}`
- `POST /support/tickets/{ticket_id}/move`

**`outreach.edit`** (19)

- `POST /calls/simulate`
- `POST /campaigns`
- `PATCH /campaigns/{campaign_id}`
- `POST /campaigns/{campaign_id}/drafts/generate`
- `POST /campaigns/{campaign_id}/targets`
- `POST /campaigns/{campaign_id}/targets/recheck`
- `DELETE /campaigns/{campaign_id}/targets/{target_id}`
- `PATCH /classifications/{classification_id}`
- `POST /communications/inbound/{row_id}/assign`
- `POST /communications/paste`
- `POST /communications/unmatched/{kind}/{row_id}/assign`
- `PATCH /conversations/{conversation_id}`
- `POST /conversations/{conversation_id}/attention/clear`
- `POST /conversations/{conversation_id}/reply`
- `PATCH /drafts/{draft_id}`
- `POST /drafts/{draft_id}/reject`
- `POST /drafts/{draft_id}/whatsapp-template`
- `POST /tasks/{task_id}/dismiss`
- `POST /tasks/{task_id}/done`

**`outreach.approve`** (10)

- `POST /calls/{call_id}/cancel`
- `POST /campaigns/{campaign_id}/send`
- `POST /campaigns/{campaign_id}/status`
- `POST /drafts/approve`
- `POST /drafts/{draft_id}/approve`
- `POST /drafts/{draft_id}/queue`
- `POST /organizations/{org_id}/calls`
- `POST /proposals/{proposal_id}/status`
- `POST /sms/templates`
- `PATCH /sms/templates/{template_id}`

**`suppression.add`** (1)

- `POST /suppressions`

**`suppression.remove`** (1)

- `POST /suppressions/{suppression_id}/remove`

**`interventions.handle`** (5)

- `POST /interventions/{intervention_id}/acknowledge`
- `POST /interventions/{intervention_id}/dismiss`
- `POST /interventions/{intervention_id}/packet`
- `POST /interventions/{intervention_id}/resolve`
- `POST /interventions/{intervention_id}/take-over`

**`pipeline.run`** (5)

- `POST /organizations/{org_id}/pipeline`
- `POST /pipeline/runs/{run_id}/cancel`
- `POST /pipeline/runs/{run_id}/pause`
- `POST /pipeline/runs/{run_id}/resume`
- `POST /pipeline/runs/{run_id}/retry`

**`knowledge.manage`** (4)

- `POST /knowledge/documents`
- `DELETE /knowledge/documents/{document_id}`
- `POST /knowledge/documents/{document_id}/approval`
- `POST /knowledge/documents/{document_id}/reindex`

**`settings.manage`** (14)

- `PATCH /agents/{key}`
- `POST /analytics/costs`
- `POST /analytics/costs/sync`
- `POST /channels`
- `PATCH /channels/{channel_id}`
- `POST /communications/ingest`
- `POST /communications/simulate`
- `POST /settings/integrations/{key}/test`
- `GET /settings/monitoring`
- `PUT /settings/policy`
- `POST /settings/test-email`
- `POST /whatsapp/templates`
- `POST /whatsapp/templates/sync`
- `PATCH /whatsapp/templates/{template_id}`

**`members.manage`** (3)

- `POST /workspaces/current/members`
- `DELETE /workspaces/current/members/{member_id}`
- `PATCH /workspaces/current/members/{member_id}`

**`privacy.manage`** (2)

- `POST /organizations/{org_id}/contacts/{contact_id}/erase`
- `GET /organizations/{org_id}/contacts/{contact_id}/export`

**`audit.view`** (2)

- `GET /audit-logs`
- `GET /audit-logs/verify`

**`billing.view`** (1)

- `GET /invoices`

**`billing.manage`** (4)

- `POST /clients/{client_id}/invoices`
- `PATCH /clients/{client_id}/onboarding/fees`
- `PATCH /invoices/{invoice_id}`
- `POST /invoices/{invoice_id}/payments`

**No workspace permission** (a session only)

- `GET /auth/me`

**Public** (no session; each checks its own token or signature)

- `POST /auth/login`
- `GET /health`
- `GET /health/db`
- `GET /metrics`
- `GET /u/{token}`
- `POST /u/{token}`
- `GET /version`
- `POST /webhooks/email/ses`
- `GET /webhooks/meta`
- `POST /webhooks/meta`
- `POST /webhooks/sms/{provider}`
- `POST /webhooks/voice/{provider}`
- `GET /webhooks/whatsapp`
- `POST /webhooks/whatsapp`

<!-- permission-matrix:end -->
