# Knowledge base setup (5A-5E)

How to run the knowledge base locally, switch from fake to real embeddings, fill in the company knowledge, and check
that retrieval works. The contracts are in `docs/ARCHITECTURE.md` (sections 5A to 5E).

## 1. Vector store

Qdrant runs in `infra/docker-compose.yml` with `make infra-up` (container `clientos-qdrant`, REST on
`127.0.0.1:6333`, `mem_limit: 768m`, telemetry off, data in the `clientos_qdrant_data` volume). `make infra-verify`
checks it answers. Local Qdrant has no API key and only listens on localhost; for a hosted Qdrant set `QDRANT_URL` and
`QDRANT_API_KEY` in `backend/.env`.

`VECTOR_STORE=memory` uses an in-process store instead (tests and offline work; nothing survives a restart, and the API
and the worker each have their own, so uploads indexed by the worker are not visible to the API: use it only in tests).

**Memory check (2026-12-11, MacBook, Docker Desktop):** Qdrant 1.15.4 uses about 160 MB idle and about 220 MB after the
full test suite (which creates and drops dozens of small collections). The whole stack (Postgres, Redis, Mailpit,
Qdrant) stays under 300 MB. A few thousand chunks of 1,536 dimensions add roughly 6 KB each (about 6 MB per 1,000
chunks), well inside the 768 MB limit.

## 2. Embeddings

| `EMBEDDING_PROVIDER` | What it does | Cost |
|---|---|---|
| `fake` (default) | Hashed bag of words, 256 dimensions. Deterministic and offline. Matches shared words only: "fees" does not find "tuition". | free |
| `openai` | `POST {EMBEDDING_API_BASE}/embeddings`. OpenAI by default; any OpenAI-compatible API works by changing the base URL and model. | `text-embedding-3-small` was $0.02 per million tokens when written; check the provider's current price |

To use OpenAI embeddings, put these in `backend/.env` only (never in code or a commit):

```
EMBEDDING_PROVIDER=openai
EMBEDDING_API_KEY=sk-...
EMBEDDING_MODEL=text-embedding-3-small
# EMBEDDING_DIMENSIONS=512   # optional: shorter vectors for text-embedding-3-* models
# EMBEDDING_USD_PER_MTOK=0.02
```

The key is only sent in the `Authorization` header and never appears in errors. A typical company knowledge base of 20
pages is about 15,000 tokens: well under one cent to index.

**Changing the model or its dimensions** gives a new, empty collection (the name includes both, see "Collection
naming" in ARCHITECTURE.md). The Knowledge page then marks every document "Needs reindex"; press Reindex on each (the
old vectors are removed from the old collection). Retrieval only searches the current collection, so nothing breaks in
between: documents are simply not found until reindexed.

## 3. Retrieval threshold

`KNOWLEDGE_MIN_SCORE` (default 0.3) is the cosine similarity a chunk needs to count as an answer. It depends on the
model: with `text-embedding-3-small`, related passages usually score 0.35 to 0.6 and unrelated ones under 0.25. After
switching models, ask the Knowledge page's test box a few questions that should and should not be answerable and move
the threshold until both behave. `KNOWLEDGE_DEFAULT_K` (5) is how many chunks are returned.

Chunking: `KNOWLEDGE_CHUNK_CHARS` (1,200) and `KNOWLEDGE_CHUNK_OVERLAP` (150, must be under half the chunk size).
Changing them takes effect for documents indexed afterwards; reindex the rest.

## 4. Company knowledge

`knowledge/company/*.md` are templates for the owner's own knowledge: company profile, services, pricing policy,
security and privacy, FAQ, Institute OS capabilities and case studies. Each has front matter (`title`, `doc_type`) and
`TODO:` markers where you write.

1. Replace every `TODO:` line with real, current facts. Delete sections that do not apply. Write one heading per
   question or topic: each heading becomes a chunk with its heading path, which is what retrieval matches.
2. Run `make knowledge-import`. Files that still contain `TODO` are skipped and listed. Imported files are indexed at
   once (no worker needed) and are **not approved**.
3. Open Agent Management, Knowledge, read each imported document and press Approve. (`make knowledge-import approve=1`
   approves on import.)
4. Edit a file and run `make knowledge-import` again: changed files get a new version and must be approved again;
   unchanged ones are left alone. With more than one workspace pass `w=<workspace-id>`.

At least services, pricing policy and FAQ must be filled for 5E to be complete.

## 5. Manual check

With the backend (`make backend-dev`), worker (`make worker`) and frontend (`make frontend-dev`) running:

1. Agent Management, Knowledge: the line under the heading names the embedding provider and model.
2. Upload a Markdown FAQ. Its status goes from "Waiting to be indexed" to "Indexed · N chunks" within a few seconds.
3. Ask one of its questions in the test box: "No answer: no approved, indexed document".
4. Approve it and ask again: the right chunk comes first, with its score and citation.
5. Unapprove it and ask again: no answer.
6. Ask something unrelated ("What is the capital of France?"): "No answer: the best match scored ... below the
   threshold".
7. Delete the document: it disappears, and the question finds nothing.
