# Analytics: definitions (19A-19E)

All numbers are for one workspace and a period (default: the last 30 days, at most 367 days),
in UTC days. Filters: `start`, `end`, `channel`, `campaign_id`.

## Funnel (19A)

| Number | Definition |
|---|---|
| Targets | Campaign targets created before the end of the period (one campaign when filtered). |
| Contacted | Organizations with at least one outbound message sent, delivered or read in the period. Bounced and failed messages do not count. |
| Replied | Contacted organizations that wrote back after their first message in the period. Automatic replies are excluded. |
| Interested | Replied organizations with a reply labelled (or corrected to) interested, pricing request, demo request or custom development request. |
| Converted | Contacted organizations that became a client in the period. |
| Response rate | Replied / contacted. |
| Interest rate | Interested / contacted. |

By channel: messages sent, delivered, failed and bounced, replies and interested replies. By
campaign and by template (WhatsApp templates, SMS DLT templates): organizations contacted,
replied and interested. A rate with nothing to divide by is shown as "–".

## Costs (19B)

The ledger (`cost_entries`) is filled from tracked usage, once per source record:

| Category | Source | Currency | Amount |
|---|---|---|---|
| inference | agent executions | USD | the execution's cost |
| discovery | discovery runs | USD | the run's estimated cost |
| email | outbound emails handed to the provider (bounces too) | USD | `EMAIL_COST_USD` |
| whatsapp | outbound WhatsApp messages (not sent by hand) | INR | `WHATSAPP_COST_INR` |
| sms | outbound SMS | INR | the cost recorded at send (`SMS_COST_INR` per part) |
| voice | calls with a duration | INR | minutes × `VOICE_COST_INR_PER_MINUTE` |
| manual | entered by the owner | any | as entered |

Rates are estimates; check the providers' current prices (docs/COSTS.md). Currencies are never
converted. Cost per qualified prospect = total / organizations whose lead ever reached Interested
or later; cost per client = total / live clients.

## Quality (19C)

| Number | Definition |
|---|---|
| Classification accuracy | Classified replies (by rule or model) whose label the owner did not correct / classified replies. |
| Opportunity acceptance | Accepted / (accepted + rejected) software opportunities reviewed in the period. |
| Proposal acceptance | Sent proposals that became a client's proposal / sent proposals. |
| Actual vs estimate | Per project with both numbers, actual days / estimated days; the mean is shown. Above 1 means over the estimate. |
| Guardrail findings | Drafts (or proposals) whose checks found at least one violation / drafts (or proposals) checked. |

## Export (19D)

`GET /analytics/export?report=series|channels|campaigns|templates|costs` returns the same rows as
the page, as CSV, with the same filters.

## Monitoring (19E)

`GET /settings/monitoring` (owners and admins): queued and running jobs, failures in the last hour
and day with the last ten failed jobs, AI calls, failures and spend today against
`WORKSPACE_DAILY_AI_BUDGET`, the email bounce rate over 24 hours, open interventions, and each
provider's circuit breaker. Alerts (15E) are sent separately.
