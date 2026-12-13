# Decision record: AI voice calls (16A)

**Status: PROPOSED, not signed.** Voice must not call anyone but the owner's own phones until
the owner signs this record and counsel has confirmed the compliance items below.

Date: 2026-12-13. Author: drafted with Claude Code from public sources (listed at the end);
nothing here is legal advice.

## Question

May ClientOS place AI voice calls to Indian businesses, and if so, how, through which
provider, and at what cost?

## Compliance rules to verify with counsel (India)

Sources are TRAI's Telecom Commercial Communications Customer Preference Regulations (TCCCPR)
2018 as amended in February 2025, and commentary on it. Each item must be confirmed for our
exact use (an AI agent calling businesses about software services) before go-live.

| # | Rule (as we understand it) | What ClientOS must do | Verified by counsel |
|---|---|---|---|
| V1 | Promotional voice calls must come from the designated **140 series**; transactional / service calls from the **1600 series**. Ordinary 10-digit numbers may not be used for commercial communication. | Use a provider that originates from a registered 140xx number (or 1600xx only for genuine service calls to existing clients). Never call from a personal number. | ☐ |
| V2 | Commercial calls go through the **DLT** platform: the business (principal entity) and its headers/templates are registered with an access provider. | Register as a principal entity on an operator's DLT portal; record the registration ids in settings (`VOICE_DLT_ENTITY_ID`). | ☐ |
| V3 | Promotional calls must not reach numbers on the **National Do Not Call registry** (DND) unless the recipient gave explicit consent; the 2025 amendment strengthens explicit consent for auto-dialled / robo calls. | Scrub every number against DND before each campaign (the provider or operator offers scrubbing); store consent with source and date; our own suppression list applies on top (16B). | ☐ |
| V4 | **Calling hours**: promotional calls only within permitted hours (commonly cited as 10:00–19:00 local time). | Hard gate in the send policy (16B): `VOICE_CALL_WINDOW` default 10:00–19:00 IST, weekdays. | ☐ |
| V5 | **AI disclosure**: say at the start that the caller is an automated assistant, for whom it calls, and why. | First utterance of every call is the disclosure (16C); the call ends if the person objects. | ☐ |
| V6 | **Recording consent** (DPDP Act 2023 and general practice): tell the person the call is recorded and why. | Disclosure includes recording; recordings kept 90 days (`VOICE_RECORDING_RETENTION_DAYS`), transcripts encrypted at rest like messages (15C). | ☐ |
| V7 | **Opt-out**: honour "don't call me" immediately and permanently. | "Stop calling" in English or Hindi ends the call and suppresses the number on every channel (16C, reusing 11C). | ☐ |
| V8 | Penalties fall on the principal entity and telemarketer, and were increased in 2025. A draft Third Amendment (consultation from March 2026) was in progress; check whether it has been notified and what it changes. | Re-check TRAI's site before go-live and at each review. | ☐ |

## Provider comparison

Two shapes are possible: (a) an all-in-one Indian voice-agent platform (telephony, speech
recognition, speech synthesis and the agent loop together), or (b) a telephony provider plus our
own agent loop. ClientOS already owns the conversation logic (16C) and policy gate (16B), so
the provider only needs to place the call, stream audio both ways or run our script, handle
barge-in, transfer, and return a transcript and recording.

| Option | Type | Indicative price (verify) | Hindi | Notes |
|---|---|---|---|---|
| Sarvam Voice Agents | All-in-one, Indian | ₹3.00–3.50 / min by plan (pay as you go ₹3.50); check whether telephony is included | Strong (Indian-language models are its focus) | Indian data residency likely; good Hindi/Hinglish fit |
| Bolna | All-in-one, Indian (open-source core) | ~₹4–8 / min (third-party figure, unverified) | Good | Can bring our own telephony and models |
| Exotel (with its voice AI or our own loop) | Telephony (Indian, 140/1600 numbers, DLT support) | Not found publicly; ask for a quote | Depends on speech stack | Strongest on Indian telephony compliance |
| Vapi (with an Indian SIP/telephony trunk) | Developer platform, global | ~$0.05 / min platform fee plus models and telephony | Depends on chosen speech models | Flexible; telephony compliance must come from the trunk provider |

Market benchmarks found for Indian voice AI: commonly ₹3–6 per minute mid-market, ₹6–9 at
enterprise scale with CRM and DLT compliance; setup fees and telephony pass-through often
excluded from headline rates.

**Latency and Hindi quality were not measured.** Before choosing, run the same five-minute
scripted Hindi + English call (16C simulator script) on the two shortlisted providers to the
owner's phone and score: time to first response, interruption handling, Hindi
comprehension of Hinglish, and voice naturalness.

## Proposed decision

1. **Do not place AI calls to prospects yet.** Build the provider-neutral parts now (16B
   interface, policy gates and fake provider; 16C conversation logic with a text simulator;
   16E post-call pipeline; 16F review UI), which need no telephony.
2. **Shortlist Sarvam (all-in-one, Hindi) and Exotel (telephony with our own loop)**; run the
   scripted test call on both to the owner's phone (16D) and pick on Hindi quality and latency
   first, then price.
3. **Go live only when** V1–V8 are verified, DLT registration and a 140-series number are in
   place, and the owner has signed below. Start with **existing clients and people who asked
   to be called** (consent on record), not cold prospects.

Estimated cost at pilot scale: 500 call minutes a month at ₹3.5–6/min ≈ ₹1,750–3,000/month plus
number rental and setup (to quote).

## Sign-off

| Role | Name | Date | Decision |
|---|---|---|---|
| Owner | | | Approve / reject |
| Counsel (V1–V8) | | | |

## Sources

- TRAI press release 11/2025 and the TCCCPR (Second Amendment) Regulations, 12 Feb 2025:
  https://cms.trai.gov.in/sites/default/files/2025-02/PR_No.11of2025.pdf,
  https://trai.gov.in/sites/default/files/2025-02/Regulation_12022025.pdf
- JSA Prism, TCCCPR amendments (Feb 2025):
  https://www.jsalaw.com/wp-content/uploads/2025/02/JSA-Prism-Telecommunications_February-2025_TCCCPR-amendments.Final_.pdf
- Bar & Bench / S.S. Rana, "TRAI's crackdown on spam calls and AI-driven telemarketing":
  https://www.barandbench.com/law-firms/view-point/trais-crackdown-on-spam-calls-and-ai-driven-telemarketing
- TRAI items from 2026 to check (possible later amendment):
  https://www.trai.gov.in/sites/default/files/2026-09/Regulation_18092026.pdf
- Sarvam Voice Agents pricing: https://www.sarvam.ai/products/voice-agents/pricing
- Indian voice AI pricing overviews (vendor-written, indicative only):
  https://edesy.in/blog/ai-voice-agent-pricing-india-2026.md,
  https://www.caller.digital/blog/voice-ai-india-pricing-cost-breakdown
