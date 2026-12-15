# knowledge

Editable files that feed the knowledge base and the agents. Only approved, non-confidential content belongs here; it is committed to git.

- `taxonomy.yaml`: industries and sub-industries the research classifier chooses from.
- `packs/<industry>/pack.yaml`: industry packs (departments, workflows, pain points as hypotheses, terminology). Shipped: `education`, `media_creator` and the `generic` fallback. A new industry is a new folder; the loader validates every pack on first use and in the tests.
- `company/*.md`: the owner's own company knowledge as templates with `TODO:` markers (company profile, services, pricing policy, FAQ, case studies, security and privacy, Institute OS capabilities, objections). A file that still contains a `TODO` is skipped on import so placeholder text never reaches retrieval. Fill them in, then run `make knowledge-import approve=1 w=<workspace-id>` (see `docs/KNOWLEDGE_SETUP.md`).
- `company/objections.md`: approved answers to common objections; the first objection gets the owner's answer as written (11F). It needs the owner's approval before it is used.
- `estimation/rate_card.yaml`: rates behind the builder's hours and cost ranges (see `docs/ESTIMATION.md`).
