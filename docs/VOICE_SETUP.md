# Voice calls (16A-16F)

AI voice calls are built but **switched off** (`VOICE_ENABLED=false`) until the decision record
`docs/decisions/voice-provider.md` is signed and counsel has verified its items V1-V8 (TRAI
140/1600 series, DLT registration, DND scrubbing, calling hours, AI and recording disclosure,
opt-out). No real provider adapter is registered yet; tests use the fake provider.

## How a call works

1. **Request** (Organizations -> contact -> *Call*, or `POST /organizations/{id}/calls`). The
   voice policy (`services/voice_policy.py`) checks every rule and the call is recorded either
   way: `blocked` with the reasons, or `queued`.
2. **Dial** (`place_call` job -> `dispatch.place_call`, the only code that reaches a voice
   provider). The policy runs again at the moment of dialling.
3. **Talk.** The provider posts events to `POST /webhooks/voice/{provider}` (header
   `X-Voice-Webhook-Secret: $VOICE_WEBHOOK_SECRET`). For each thing the person says, ClientOS
   answers with the next line of the call script (`agents/voice/conversation.py`) and whether to
   continue, end or transfer. The script: AI and recording disclosure, permission, at most two
   questions, one value sentence from the approved proposal, an interest check, close. "Stop
   calling" (English, Hindi, Hinglish) ends the call and suppresses the number on every channel;
   asking for a person or about pricing hands over to the owner (transfer to
   `VOICE_TRANSFER_NUMBER`, or a callback). The AI never quotes prices.
4. **After the call** (`ingest_call` job, 16E): the call is written to the conversation (agent
   lines outbound, the person's words inbound, encrypted), classified and qualified like any
   reply; an interested person, a request for a person or a pricing question opens an
   intervention for the owner. Recordings are forgotten after `VOICE_RECORDING_RETENTION_DAYS`.
5. **Review** under Communications -> Calls: status, why a call was blocked, transcript,
   recording, outcome; and *Try the call script*, a text simulator that calls nobody.

## Policy rules

| Rule | Setting | Default |
|---|---|---|
| Voice switched on | `VOICE_ENABLED` | false |
| Consent (not suppressed, not opted out, opt-in or strong basis) | contact consent fields | |
| DND scrub, clear and recent, for promotional calls without explicit consent | `VOICE_DND_MAX_AGE_DAYS` | 7 |
| Calling hours and days (local time, `SEND_TIMEZONE`) | `VOICE_CALL_START_HOUR`, `VOICE_CALL_END_HOUR`, `VOICE_CALL_WEEKDAYS` | 10, 19, Mon-Sat |
| Calls a day per workspace | `VOICE_DAILY_CAP` | 20 |
| Days between attempts to one contact (unless a callback is due) | `VOICE_RETRY_DAYS` | 3 |
| Not declined, campaign active, conversation not taken over | | |
| Outside production, only allow-listed numbers | `ALLOWED_RECIPIENTS` | |
| A calling number and a provider | `VOICE_FROM_NUMBER`, `VOICE_PROVIDER` | |

Record DND scrub results on each contact (*DND clear* / *On DND*, or
`PUT /organizations/{org}/contacts/{contact}/dnd`); the provider or operator does the scrub.

## Before the first real call (16D)

1. Sign the decision record; register as a principal entity on DLT and get a 140-series number.
2. Write `app/integrations/voice/<provider>.py` (place, end, transfer, `parse_webhook`), register
   it in `app/integrations/voice/__init__.py`, and configure the provider's barge-in
   (interruption) handling and its recording retention (not longer than ours).
3. Set `VOICE_PROVIDER`, `VOICE_FROM_NUMBER`, `VOICE_TRANSFER_NUMBER`, `VOICE_WEBHOOK_SECRET`,
   `VOICE_ENABLED=true` in staging, with `ALLOWED_RECIPIENTS` set to your own phones only.
4. Call your own phone: check the disclosure, interrupt the agent mid-sentence, ask for pricing
   (handover), say "call mat karo" (ends and suppresses), and open the transcript and recording
   under Calls.
