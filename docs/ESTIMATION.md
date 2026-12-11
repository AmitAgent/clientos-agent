# Workload impact and cost estimation (6I)

The impact stage of the builder turns the automation design (6H) and the blueprint (6G) into three numbers, each a
**range** (low, base, high), never a single figure: hours freed per month, build effort in person-days, and an
owner-only price band. It is plain arithmetic in `backend/app/services/impact_estimator.py`: the same inputs always
give the same outputs, and no model is called.

Every input is listed with the estimate, labelled `confirmed` (the owner entered it), `sourced` (from research) or
`assumption`. Proposals show these assumptions next to the hours; they never promise an outcome.

## Inputs, in order of preference

For each automated workflow the estimator needs three values:

| Input | Meaning | Unit |
| --- | --- | --- |
| frequency | how often the task happens, per person | times per month |
| minutes | how long one task takes by hand | minutes |
| people | how many people do it | people |

Each comes from the first source that has it:

1. **Confirmed by the owner**: values entered under "Enter confirmed values" in the Impact stage
   (`PUT /organizations/{id}/builder/impact/overrides`). Kept across re-runs while the automation exists.
2. **The inefficiency's assumptions** (6D) for that workflow, recognised by unit: "per day" is multiplied by 22
   working days, "per week" by 4.33, "per month" by 1; "minutes" and "people" as they are.
3. **The rate card default** (`knowledge/estimation/rate_card.yaml`, `default_assumptions`), labelled `assumption`.

## Hours freed per month

```
automated share = current steps replaced by an automated proposed step / current steps
hours (low)     = frequency.low  x minutes.low  x people.low  x share / 60
hours (base)    = frequency.base x minutes.base x people.base x share / 60
hours (high)    = frequency.high x minutes.high x people.high x share / 60
```

A proposed step counts when it is `automated` and lists the current step keys it replaces (`maps_to`); new steps and
human checkpoints save nothing. When low equals high (for example every input is confirmed as one value), the range
is widened by `min_spread` (default 20%) either side, so no estimate is ever a single figure. The organization's
total is the sum over its automations. Hours are rounded to two decimals.

## Build effort in person-days

```
module size  = key screens + data entities + automation triggers of the module
               (up to 3: simple, up to 7: standard, more: complex)
effort       = sum(module_days[size] per module)
             + integration_days x integrations
             + trigger_days x automation triggers
effort range = effort x (1 + overhead)   (low with low, base with base, high with high)
```

`module_days`, `integration_days`, `trigger_days` and `overhead` (setup, testing, training, handover) are ranges in
`knowledge/estimation/rate_card.yaml`. The file is read on every run: edit it to match how you work, then re-run the
impact stage. The breakdown per module, integration and trigger is stored with the estimate.

## Price band (owner only)

```
price (low)  = effort.low  x day rate low
price (base) = effort.base x (day rate low + high) / 2
price (high) = effort.high x day rate high
```

The day rate comes from your approved pricing-policy knowledge: a line such as `Day rate: INR 6,000 to 9,000` in
`knowledge/company/pricing_policy.md` (import and approve it, see `docs/KNOWLEDGE_SETUP.md`). Without one the
estimate says so and has no price band. The price band is stored with the estimate and shown in the Impact stage
marked "only you see this"; it is never written into a proposal or an export.

## Proposal export

Proposals export as HTML or PDF (`GET /proposals/{id}/export?format=html|pdf`, buttons in the proposal view). The
page embeds Noto Sans and Noto Sans Devanagari (`backend/app/templates/fonts`, SIL Open Font License), so Hindi
renders the same everywhere. PDF needs Chromium or Google Chrome: it is found on PATH (`chromium`, `google-chrome`,
`chrome-headless-shell`), in `/Applications`, or in the Playwright cache; otherwise set `PDF_CHROMIUM_PATH` in
`backend/.env` to the browser binary. On a Linux server, `apt install chromium` is enough. The company name and
contact lines come from the approved `company_profile` knowledge: start it with `Company name: <your name>`.
