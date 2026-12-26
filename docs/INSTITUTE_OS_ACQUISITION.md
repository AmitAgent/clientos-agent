# Institute OS product acquisition mode

How ClientOS Agent finds, contacts and converts schools and coaching institutes for Institute OS,
our existing multi-tenant SaaS product. This is not a custom software campaign: no blueprint or
proposal is made for these prospects.

> Website institute ko dikhati hai. Institute OS institute ko chalata hai.

## 1. Product facts (read before any message goes out)

`knowledge/company/institute_os_capabilities.md` is the source of truth. As of December 2026:

- Positioning, word for word: "Institute OS is an integrated digital management system for schools
  and coaching institutes." The Hindi text is in `services/products.py`.
- It is an already-built multi-tenant SaaS product. It has been tested with demo data and is now
  preparing for its first real-institute pilot. Never call it a new software development project,
  and never say an institute already uses it.
- A check on a real phone and the final quality gate have not been done.
- Built and tested in development: students and admissions, academic structure, staff, fees and
  receipts, attendance, exams and marks, homework and timetable, a read-only parent view, owner
  dashboard, public website and admission enquiry.
- Built with mock services only, so **do not offer**: WhatsApp receipts, email notifications, AI
  content tools, YouTube connection.
- Not confirmed: payment gateway, SMS, accounting integrations, student portal. Do not offer them.
- Never promise savings, percentages or custom development.

When a fact changes, update the capability file and `backend/app/services/products.py` together.

## 2. What exists and what is missing

| Need | State | Where |
|---|---|---|
| Discovery of institutes | Exists (Google Places); free-text location or a radius | `services/discovery.py` |
| CSV import, duplicate merge | Exists | `services/csv_import.py`, `services/duplicates.py` |
| Research with sources | Exists | `services/research.py` |
| Campaigns, approval, edit, reject | Exists | `services/campaigns.py`, `services/outreach.py` |
| Opt-out, suppression, consent | Exists | `services/consent.py` |
| Email and WhatsApp sending | Exists; provider accounts not set up | `services/dispatch.py` |
| Replies, lead stages, demos, clients | Exists | `services/replies.py`, `services/leads.py`, `services/demos.py` |
| **Institute OS campaign mode** | **Added by this change** | `services/products.py` |
| Contacts from public pages | Exists: research saves emails and phone numbers from the official website, with source and verification status | `services/research_contacts.py` |
| Student strength and its source | Exists: form, list filter, CSV import, merge | `services/student_strength.py` |
| Radius search | Exists: center and radius up to 50 km | `integrations/discovery/geo.py` |
| Field-visit brief | Exists: **Visit brief** on the organization, printable | `services/visit_brief.py` |
| Onboarding handoff to Institute OS | Exists: **Onboarding** tab on the client; no automatic account creation | `services/onboarding.py` |

## 3. What this change does

- A campaign has an optional `product_key`. Empty means custom software, as before.
- `product_key=institute_os` drafts with prompt `outreach_product_intro` v1, using the fixed product
  offer and discovery topics instead of custom-software workflows and opportunities.
- Every draft carries a fixed line with the product positioning above. Removing it by editing
  blocks approval.
- The New campaign screen has a **Selling** selector.
- Migration `a1f4c7d92e10` adds `campaigns.product_key`.

- A pipeline run with an Institute OS campaign goes from research to the first message. The
  workflow, opportunity, blueprint and proposal steps do not run.
- An organization in an Institute OS campaign that is not archived cannot be put through the
  custom software builder, from the Builder tab or a pipeline run. Archiving the campaign lifts this.
- Institute OS messages always need a person's approval, even if `REQUIRE_APPROVAL` is turned off.
  This includes replies to them.
- The visit brief includes a demonstration plan (`demo_steps` in `services/products.py`).

Unchanged: consent gate, send policy, approval, suppression, custom-software campaigns.

Known limit: reply drafts are not product-aware. They rely on the approved company knowledge, so
import and approve the capability file (step 4 below) and review every reply.

## 4. Setup before the first campaign

1. **Migrate the database before deploying the new code** (`make db-migrate` locally). The
   container's `all` command does not run migrations; `docker-entrypoint.sh migrate` does.
2. Fill `knowledge/company/company_profile.md` (company name and contact) or set
   `OUTREACH_COMPANY_NAME`. Without a sender name, drafting stops with `sender_unknown`.
3. Fill `knowledge/company/pricing_policy.md` before anyone discusses price.
4. Import and approve the knowledge: `make knowledge-import approve=1 w=<workspace-id>`.
5. Set providers in the backend environment (never in Git):

| Purpose | Variables |
|---|---|
| Drafting | `LLM_PROVIDER=groq`, `GROQ_API_KEY` |
| Discovery | `DISCOVERY_PROVIDER=google_places`, `GOOGLE_PLACES_API_KEY`, `DISCOVERY_MAX_COST_USD` |
| Research | `SEARCH_PROVIDER=tavily`, `TAVILY_API_KEY` |
| Email (SES) | `SES_REGION`, `SES_CONFIGURATION_SET`, `SES_SNS_TOPIC_ARNS`, `SES_DKIM_TOKENS`, `PUBLIC_BASE_URL`, `EMAIL_FOOTER_ADDRESS` |
| WhatsApp | `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_BUSINESS_ACCOUNT_ID` |
| Test safety | `ALLOWED_RECIPIENTS` (your own addresses) |

Follow [EMAIL_SETUP](EMAIL_SETUP.md) (domain verification, SPF, DKIM, DMARC, AWS credentials) and
[WHATSAPP_SETUP](WHATSAPP_SETUP.md) (business verification, webhook, templates). Keep
`REQUIRE_APPROVAL` on.

## Contacts saved by research

Research saves each email address and phone number it reads on the institute's own website as a
contact, with the page it came from (migration `d8a1c5e37f60`).

| Status | Meaning | Email outreach |
|---|---|---|
| Found on the official website | Printed on their site, nothing doubtful | May be drafted; you approve it |
| Check before use | Another company's domain, a named person, several phone numbers, or a site that search guessed | Blocked until you press **Mark verified** |
| Verified by a person | You checked it | May be drafted; you approve it |

It never changes a contact you entered, and does not bring back one that you deleted or corrected,
or one that opted out or was erased. It saves at most 10 new contacts per run. It never records an
opt-in, so WhatsApp, SMS and calls stay blocked as before.

## 5. WhatsApp: not a cold-outreach channel

The app sends a business-initiated WhatsApp only as an approved Meta template to a contact who has
**opted in**. A public phone number is not an opt-in, so such targets are skipped or become manual
tasks. When a template is used, the recipient gets the **template text, not the draft**, so the
Institute OS template must include the pilot status wording itself.

For first contact use email to publicly listed office addresses, or a field visit. Ask for
WhatsApp opt-in during the visit.

## 6. Running the Biraul, Benipur, Darbhanga pilot

Target: private schools and coaching institutes within about 50 km of Biraul, Benipur and Darbhanga,
preferably with more than 200 students. This is internal: keep it out of `knowledge/company/`,
which the AI may quote to prospects.

1. Discover three times (location `Biraul, Bihar`, `Benipur, Bihar`, `Darbhanga, Bihar`; industry
   `Education`; target type `private school`), then again for `coaching institute`.
   For the 50 km radius, enter each town's center (latitude, longitude copied from Google Maps) and
   50 km, the largest radius allowed. The circles overlap; duplicates are skipped.
2. Check student strength by hand. Record strength on the
   organization with its source and the date you checked it. Leave it empty when unknown; never
   estimate it. The app refuses a strength without a source.
3. Run research. It saves the public contacts it finds. Open **Contacts**, check the ones marked
   **Check before use**, and add by hand only what is missing.
4. "No public evidence found" is not the same as "uses no software".
5. New campaign, **Selling: Institute OS**, channel email. Add targets with
   **Minimum students** 201 and generate drafts. That leaves out institutes known to be smaller and
   keeps those with an unknown strength, for you to check.
6. Approve a small batch (5 to 10). Check recipient, source and every claim before sending.
7. Track replies and lead stages; book demos for interested institutes.
8. When an institute agrees, convert the lead and start **Onboarding** on the client: account owner,
   package, fees and the checklist. Create the institute in Institute OS yourself. Never record
   passwords or student records in ClientOS Agent.

Before a visit, open the organization and print its **Visit brief**: contacts, sourced facts, recent
messages, the questions to ask and what not to promise. The questions are in `services/products.py`.

50 discovered institutes does not mean 50 contactable ones.

## 7. Phases

- **Phase 2, qualification (done):** `student_strength`, `student_strength_source`,
  `student_strength_verified_at` on organizations (migration `b7e2d5a91c34`; unknown stays empty),
  shown and filterable; CSV import columns.
- **Phase 3, area search (done):** a latitude, longitude and radius option on discovery criteria, passed to
  Google Places.
- **Phase 4, visit brief (done):** a read-only page built from the organization, contacts, research,
  communications and product questions.
- **Phase 5, onboarding (done):** owner, package and fee fields and a checklist after conversion
  (migration `c3f8a6b20d47`). No passwords or student records.

## 8. Pilot acceptance

- [ ] An Institute OS campaign can be created and its drafts name no unverified feature.
- [ ] Each first message is reviewed by a person before sending.
- [ ] A test send to an `ALLOWED_RECIPIENTS` address arrives.
- [ ] An opt-out suppresses further messages.
- [ ] A custom-software campaign behaves as before.
