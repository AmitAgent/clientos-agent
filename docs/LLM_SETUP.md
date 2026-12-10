# LLM setup (3A)

How to switch from the offline fake LLM to Groq, what each tier costs, and the manual check to run once a key is
in place. The contract is in `docs/ARCHITECTURE.md` ("LLM provider layer").

## 1. API key

1. Create a key at [console.groq.com/keys](https://console.groq.com/keys).
2. Put it in `backend/.env` only, never in code, the frontend, or a commit:

   ```
   LLM_PROVIDER=groq
   GROQ_API_KEY=gsk_...
   ```

   `backend/.env` is git-ignored and `make check-repo` fails if one is tracked. The key travels only in the
   `Authorization` header. Logs never contain it, and they never contain prompt or reply text either; a test
   enforces both.
3. Optional: set a spending limit for the project in the Groq console.

## 2. Tiers, models and prices

Code asks for a tier, never for a model:

| Tier | Setting | Default model | Default price (USD per 1M tokens, in / out) |
|---|---|---|---|
| `fast` | `LLM_MODEL_FAST` | `openai/gpt-oss-20b` | 0.17 / 0.36 |
| `smart` | `LLM_MODEL_SMART` | `openai/gpt-oss-120b` | 0.33 / 0.71 |

Prices are only used for the `cost_usd` estimate and live in `LLM_{FAST,SMART}_{INPUT,OUTPUT}_USD_PER_MTOK`.
The sources consulted for 3A disagreed on current Groq prices, so **check the
[Groq models page](https://console.groq.com/docs/models) and update the settings**, especially after changing
a model. Using another Groq model, for example `LLM_MODEL_FAST=llama-3.1-8b-instant`, needs no code change.

The gpt-oss models reason before answering, and reasoning tokens count toward `max_tokens`. An empty reply with
`finish_reason="length"` means `max_tokens` was too small.

## 3. Retries and timeouts

| Setting | Default | Meaning |
|---|---|---|
| `LLM_TIMEOUT_SECONDS` | 60 | Per attempt. |
| `LLM_MAX_ATTEMPTS` | 3 | Tries in total. |

429 (waiting the `retry-after` seconds Groq sends, at most 30), 498 (flex capacity), 5xx, timeouts and connection
errors are retried with exponential backoff (1 s, 2 s, ...). 401/403 and an unknown model raise
`LLMConfigError`; other 4xx raise `LLMError`; exhausted retries raise `LLMUnavailable`.

## 4. JSON mode (3B)

Structured calls (`run_structured`) send `response_format={"type": "json_object"}`. Groq then guarantees
syntactically valid JSON or answers 400 `json_validate_failed`; the structured layer repairs either case, and
validates the schema itself because JSON mode does not.

## 5. Switching provider

`LLM_PROVIDER` picks a registered adapter: `fake` (default, offline, free) or `groq`. A new provider is one module in
`backend/app/integrations/llm/` that implements `LLMClient.generate`, calls `register_llm_provider`, and is
imported in `_load_builtin_providers()`. Callers do not change.

## 6. Manual test

Offline: `make llm-smoke`

Real (one Groq call, fractions of a cent): `make llm-smoke p=groq`, and for the strong tier
`make llm-smoke p=groq tier=smart`.

Expected: a one-sentence answer, then a line such as
`provider=groq model=openai/gpt-oss-20b tier=fast input=… output=… cost=~$0.0000… finish=stop attempts=1`.

| Date | Command | Result | By |
|---|---|---|---|
| | `make llm-smoke p=groq` | not run yet: no API key configured | |
