# knowledge

Editable knowledge files that are ingested into the knowledge base (Phase 5):

- `packs/<industry>/pack.yaml` – industry packs: departments, workflows, pain points (as hypotheses) and terminology
  for one taxonomy industry, plus `packs/generic/` as the fallback (subphase **5E**). A new industry needs only a new
  folder; the loader validates every pack on first use and in the tests.
- `company/` – the owner's own company knowledge as Markdown templates with `TODO:` markers; fill them in and run
  `make knowledge-import` (subphase **5E**, see `docs/KNOWLEDGE_SETUP.md`)
- `objections/` – approved objection responses (subphase **11F**)
- `taxonomy.yaml` – industries and sub-industries the research classifier chooses from (subphase **4E**)

Only approved, non-confidential content belongs here; it is committed to git.
