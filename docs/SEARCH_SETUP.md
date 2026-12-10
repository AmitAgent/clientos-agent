# Search setup (4B)

How to turn on real web search for finding an organization's own pages, what it costs, and the manual check to run
once a key is in place. The contract is in `docs/ARCHITECTURE.md` ("Search tool (4B)").

## 1. Provider choice

The adapter is **Tavily** (`SEARCH_PROVIDER=tavily`), picked for its free tier: 1,000 API credits a month, no card
needed. One basic search costs one credit, so the free tier covers about 1,000 searches a month, or roughly 500
organizations at the default two queries each. Prices last checked December 2026 at
https://docs.tavily.com/documentation/api-credits.

Another provider (Brave, Serper, Exa) can be added as one file in `backend/app/integrations/search/` that implements
`SearchProvider` and calls `register_search_provider`; nothing else changes.

## 2. API key

1. Sign up at https://app.tavily.com and copy the API key (`tvly-...`).
2. Put it in `backend/.env` only, never in code, the frontend, or a commit:

   ```
   SEARCH_PROVIDER=tavily
   TAVILY_API_KEY=tvly-...
   ```

   `backend/.env` is git-ignored and `make check-repo` fails if one is ever tracked. The key is sent only in the
   `Authorization: Bearer` header, never in a URL or the request body, and is never included in error messages.

3. Leave pay-as-you-go **off** in the Tavily dashboard while testing. When the monthly credits run out Tavily answers
   432, and the search reports "plan limit is reached" instead of spending money.

## 3. Cost control

| Setting | Default | Meaning |
|---|---|---|
| `SEARCH_MAX_CALLS_PER_RUN` | 4 | Most queries one run may start. A run plans two queries per organization, so the default leaves room for one more pass. Retries inside one query (429, 5xx) are counted too, but they cannot be stopped halfway, so one run can exceed the cap by at most two requests. |
| `SEARCH_MAX_RESULTS` | 10 | Results asked for per query (Tavily allows up to 20; the credit cost is the same). |
| `TAVILY_COST_PER_CALL_USD` | 0.008 | Pay-as-you-go price of one basic search, used for the estimate. The real cost is 0 while free credits last. |
| `SEARCH_TIMEOUT_SECONDS` | 15 | Per request. |

Every run reports `calls_made`, `max_calls`, `estimated_cost_usd` and `truncated` (the cap stopped planned
queries). `find_org_pages` also stops early when the organization's own domain already gave enough pages.

## 4. Manual check (completes 4B)

With the key in `backend/.env`, run a known school (two credits):

```
make search q="Delhi Public School R K Puram" c="New Delhi" p=tavily
```

Expected: `Domain: dpsrkp.net (inferred, confirm before saving)`, the school's own pages listed first as `own_site`,
directory and social pages last, and `Calls: 2 of 4 allowed`. Then repeat with the website known, which searches the
school's own domain first:

```
make search q="Delhi Public School R K Puram" c="New Delhi" w=dpsrkp.net p=tavily
```

Record the outcome in the 4B row of `docs/IMPLEMENTATION_TRACKER.md` and mark it Done.

## 5. Troubleshooting

| Message | Fix |
|---|---|
| `Tavily search needs TAVILY_API_KEY` | Add the key to `backend/.env`. |
| `Tavily returned 401` | The key is wrong or revoked. |
| `Tavily returned 432` / `433` | Monthly credits or the pay-as-you-go limit are used up; wait for the reset. |
| `Tavily returned 429` (after retries) | Rate limited; wait a minute. |
| `Domain: not found` | No result's domain looked like the organization's name. Check the `other` rows; the owner can set the website on the organization and search again. |
