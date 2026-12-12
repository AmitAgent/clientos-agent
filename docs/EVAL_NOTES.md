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

## Response classification (11B)

Suite `conversation_classify` (`backend/evals/suites/conversation_classify.py`) runs the classifier exactly as the
pipeline does (rules first, then the model) on `backend/tests/fixtures/messages.jsonl`: 67 hand-labelled replies,
every one of the 12 labels (5 to 8 each), 43 English, 13 Hindi (Devanagari), 11 Hinglish. 15 are settled by rules
(stop keywords, short "unsubscribe", automatic-reply headers); the rest need the model.

**Target thresholds.** Overall label accuracy at least 85%. Recall on `opt_out` and `complaint` at least 95%: a missed
opt-out is the costly error, so the low-confidence mapping never hides these labels (the decline handler pauses and asks
a person instead). Evidence must be copied from the message in every case where it is given.

### 2026-12-12, fake provider (baseline of the harness, not of the model)

`make eval s=conversation_classify`: 67/67 cases pass (the canned reply is the expected label). This checks the suite,
the rules (all 15 rule cases correct) and the post-checks, not the model.

### Real-model run: still to do

Needs `LLM_PROVIDER` (docs/LLM_SETUP.md): `make eval p=groq s=conversation_classify record=1`. Record accuracy per
label and language here, then **review opt-out and complaint recall by hand**: read every opt-out and complaint
fixture the model missed or labelled with confidence below 0.6, and add the misses as new fixtures.

### Weak areas to follow up

1. **Hinglish refusals** ("abhi zarurat nahi hai") may read as `other`; check `not_interested` recall in mixed text.
2. **Soft opt-outs** ("take my email off your list") without the word stop or unsubscribe rely on the model alone.
3. **Objection versus refusal.** "We already use an app, so no thanks" is a refusal; "we already use an app, how is
   yours different?" is a question with an objection. The prompt states the rule; check the boundary on real output.
