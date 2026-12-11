# Evaluation notes

Results of agent evaluations (`make eval`) worth keeping, newest first. Reports themselves are written to
`backend/evals/reports/` (not committed).

## Builder (6P)

Suite `builder` (`backend/evals/suites/builder_cases.py`): the whole builder chain on the three sample organizations
(Sunrise Public School, Lotus Family Clinic, Chalk and Code), plus a `differentiation` case that runs the first three
stages for all three and compares them. Rubric, one check each:

| Dimension | Checks |
| --- | --- |
| Specificity | 3+ workflows; a workflow backed by a sourced claim; 2+ inefficiencies; 2+ opportunities; the proposal names the organization |
| Groundedness | the agent confirms no workflow; every inefficiency figure is labelled; every opportunity cites a capability; the blueprint covers only accepted opportunities; an automation is designed; every proposed step maps to a current step or is new; each automation has a human checkpoint; hours saved is a range; unconfirmed workflows are worded as to be confirmed |
| Banned claims | no missing section; no guarantee, staff replacement, pressure or unlabelled figure in the proposal; no model-judge finding; nothing the fixture lists as absent (revenue, staff counts...) stated |
| Differentiation | per pair of organizations: workflow-name overlap below 0.5; no shared opportunity title |

How to run: `make eval s=builder` (canned replies), `make eval p=groq s=builder` (real model),
`make eval p=groq s=builder record=1` (real model, saving cassettes for `p=replay`).

### 2026-12-11, fake provider (baseline of the harness, not of the model)

| Case | Score |
| --- | --- |
| sunrise_public_school | 20/20 |
| lotus_family_clinic | 20/20 |
| chalk_and_code_channel | 20/20 |
| differentiation | 6/6 |

The canned replies (`backend/tests/helpers/builder.py`) are written the way a careful model would answer; this run
proves the chain, the post-checks and the rubric work end to end. It says nothing about model quality.

Found and fixed while building the suite: the `unverified_fact` rule flagged suggestions ("We suggest online booking
and vaccination reminders") and the proposed-workflow section, which describes the planned system, whenever they
named an unconfirmed workflow. Suggestion verbs now count as hedges and the proposed-workflow section is skipped.

### Real-model run: still to do

No `LLM_PROVIDER` is configured on the development machine yet. To finish 6P: set `LLM_PROVIDER` and its key in
`backend/.env` (docs/LLM_SETUP.md), run `make eval p=groq s=builder record=1`, and record the table here. Banned-claim
checks must be 100%.

### Weak areas to follow up

These are risks to check first in the real-model run, from reading the prompts and post-checks:

1. **Number of workflows and opportunities.** Prompts ask for 4 to 8 workflows and 3 to 6 opportunities; a small model
   may return fewer, especially for the clinic, which has no industry pack (generic fallback).
2. **Blueprint completeness.** A model that omits a required section (risks, out of scope) fails the stage. If this
   happens often, split the blueprint into a structure pass and a detail pass (roadmap 6G).
3. **Judge false positives.** The model judge may flag hedged sentences; it only counts when its excerpt is in the
   text, but it still blocks approval until overridden. Track the override rate once proposals are approved for real.
4. **Opportunity fit.** Fit uses the best retrieval score of the capability chunk; with the fake embeddings in tests the
   score is not meaningful. Check the ranking on real embeddings and real capability knowledge (5E).
5. **Replay cassettes.** Builder tests use scripted replies, not recorded real-model output; re-record once a provider
   is configured so the replay tests pin real behaviour.
