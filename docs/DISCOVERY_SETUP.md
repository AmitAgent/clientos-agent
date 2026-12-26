# Discovery setup (2I)

How to turn on Google Places discovery, what it costs, what Google's terms allow us to keep, and the manual check
to run once a key is in place. The provider contract is in `docs/ARCHITECTURE.md` ("Discovery provider contract").

## 1. API key

1. In Google Cloud Console, create (or pick) a project with billing enabled and enable **Places API (New)**.
2. Create an API key. Restrict it: *API restrictions* → Places API (New) only; *Application restrictions* → the
   server's IP addresses once deployed.
3. Put it in `backend/.env` only, never in code, the frontend, or a commit:

   ```
   DISCOVERY_PROVIDER=google_places
   GOOGLE_PLACES_API_KEY=...
   ```

   `backend/.env` is git-ignored and `make check-repo` fails if one is ever tracked. The key is sent only as the
   `X-Goog-Api-Key` header, never in a URL, and is never included in error messages.

4. In Cloud Console, also set a **daily quota** on Places API (New) and a **budget alert** as a second guard
   behind the per-run cap below.

## 2. Cost control

| Setting | Default | Meaning |
|---|---|---|
| `DISCOVERY_MAX_COST_USD` | 0.50 | Estimated spend allowed per run. Checked before every request, retries included; the run stops and is marked `truncated` instead of exceeding it. |
| `DISCOVERY_MAX_RESULTS` | 60 | Most organizations per run, whatever the requested quantity. |
| `GOOGLE_PLACES_SEARCH_COST_USD` | 0.035 | Estimated cost of one Text Search request (Enterprise SKU). |
| `GOOGLE_PLACES_DETAILS_COST_USD` | 0.02 | Estimated cost of one Place Details request. |

Why Enterprise: the search field mask asks for `websiteUri` and phone numbers, which put Text Search on the
Enterprise SKU (listed at $35 per 1,000 requests at the time of writing, after a monthly free allowance). One
request returns up to 20 places *with* those fields, so a run makes one call per 20 results and no per-place
details calls. With the defaults, 60 results cost about 3 calls (~$0.105). Requests never ask for reviews,
photos, ratings or opening hours.

The cost values are estimates, not invoices. **Check them against Google's current
[pricing list](https://developers.google.com/maps/billing-and-pricing/pricing) and
[Places SKU details](https://developers.google.com/maps/billing-and-pricing/sku-details/places)** and adjust the
settings if they changed. Failed requests are counted too, so the estimate errs high.

Area search: Google restricts a text search only to a rectangle, so the provider searches the rectangle around the
circle and drops places outside the radius. Dropped places still use up a call, so a run can cost more calls per
organization added. Google returns at most 60 results per search: for a large area, run several smaller circles.

Retries: 429 and 5xx responses and network errors are retried up to 3 attempts with exponential backoff (0.5 s,
1 s). 400, 401 and 403 are not retried and surface as a readable `DiscoveryError`.

## 3. Terms of service: what we may store

From Google's [Places API policies](https://developers.google.com/maps/documentation/places/web-service/policies)
and the [Service Specific Terms](https://cloud.google.com/maps-platform/terms/maps-service-terms) as read when
2I was written. Re-check them before relying on this in production; this is not legal advice.

- **Place IDs may be stored indefinitely.** The provider returns them as `source_ref`. Google recommends
  refreshing IDs older than 12 months.
- **Other Places content (name, address, phone, website, category) must not be pre-fetched, cached or stored**
  beyond the exceptions the terms allow. Latitude/longitude may be cached for at most 30 days. We request
  them only in an area search, to check the distance, and never store them.
- **Attribution**: Places data shown without a Google map must carry Google attribution. Every result has
  `attribution = "Data from Google Maps"`; the review UI (2J) must display it.

**Current behaviour (2J):** a discovery run saves each new result as an ordinary organization record: name,
address, city, state, country, website, phone, with the place ID in `source_ref` and the attribution in
`notes`. That is a product decision the owner still has to confirm against the terms; the options below remain
open. The single place to change it is `organization_columns` in `backend/app/services/discovery.py`.

Options that were considered:

- Store the `place_id` permanently. Treat other fields from Google as display data: show them fresh for review
  using `GooglePlacesProvider.get_place(place_id)` rather than keeping a long-lived copy.
- An organization the owner adds or verifies is their own CRM record, not a cache of Places content. Decide
  explicitly (with the terms in hand) which fields 2J copies into `organizations` when the owner accepts a
  result, and record that decision in `docs/ARCHITECTURE.md`.
- `provider.discover()` itself stores nothing; only the caller can create a caching problem.

## 4. Manual test

Offline (fake provider, free):

```
make discover n=5
```

Real Google call (billed: one Text Search request, about $0.035):

```
make discover p=google_places n=10
```

Defaults are *private school* in *Patna, Bihar, India*, industry *Education*. Other searches:
`make discover p=google_places n=5 t="hospital" l="Gaya, Bihar, India" i=Healthcare k="multispeciality"`.

Expected: about 10 real Patna schools, most with a website or phone, each with a `google_places:ChIJ...` id,
followed by `10 found, 1 billable calls, ~$0.0350` and the attribution line. Record the date and outcome of the
first real run below.

| Date | Search | Result | By |
|---|---|---|---|
| | private school, Patna (n=10) | not run yet: no API key configured | |
