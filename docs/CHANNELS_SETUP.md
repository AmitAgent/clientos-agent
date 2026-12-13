# Post-MVP channels: SMS, website forms, LinkedIn, Messenger and Instagram (17A-17D)

Every channel goes through the same gates as email and WhatsApp: the consent gate
(`services/consent.py`), the send policy (`services/send_policy.py`) and the one sending path
(`services/dispatch.py`). Do-not-contact blocks, organization suppressions and any suppression of
the contact's email or phone stop every channel.

| Channel | How it is sent | Needs before the first message |
| --- | --- | --- |
| SMS | Automatically, through an SMS provider, with its DLT ids | SMS opt-in (or a strong consent basis), a registered DLT template the text matches, `SMS_DLT_ENTITY_ID` |
| Website form | Never automatically: an assisted task with the form link | The organization's website or contact form page |
| LinkedIn | Never automatically: an assisted task with the profile link | The contact's LinkedIn profile URL |
| Messenger / Instagram | Automatically, only as a reply within `META_REPLY_WINDOW_HOURS` (24) of their last message; otherwise an assisted task | They wrote to the page; their sender id is linked to the contact |

## SMS (17A)

Indian commercial SMS falls under TRAI's TCCCPR rules: the business registers on an operator's
DLT portal as a principal entity, registers its sender id (header) and every content template,
and each message carries the entity id and template id. Unregistered text is dropped by the
operator, so ClientOS refuses it first.

1. Register on a DLT portal (Jio, Airtel, Vi or BSNL); note the **principal entity id**.
2. Register a header (six letters, for example `ACMESW`).
3. In ClientOS, **Communications, Channels, SMS templates**: write each template with
   `{#var#}` for the parts that change (at most 30 characters each), then register the same text
   on the portal and record the template id it gives; mark it registered.
4. Set `SMS_DLT_ENTITY_ID` and `SMS_WEBHOOK_SECRET`; add an SMS channel (kind `sms`, provider
   name, `sender_address` = the header, `settings.inbound_number` = the long code that receives
   replies, if any).
5. Point the provider's reply and delivery-receipt webhook to
   `https://<api>/webhooks/sms/<provider>` with the header `X-SMS-Webhook-Secret`.

A reply with a stop word (STOP, UNSUBSCRIBE, बंद करो, band karo and the rest of the WhatsApp list)
suppresses the number for SMS, clears the SMS opt-in and withdraws queued SMS, drafts and tasks.
Replies from unknown numbers wait under **Messages from unknown senders**.

**Not done:** no real SMS provider adapter is registered (only `fake`, for tests). Choosing one
(MSG91, Gupshup, Exotel or the operator's own) and writing its adapter in
`app/integrations/sms/` is the remaining step; it needs the provider account and DLT
registration, which only the owner can do.

## Website forms (17B)

Set **Contact form page** on the organization (or its website is used). An approved `form`
draft becomes a task: open the link, paste the text, submit the form yourself, mark the task done
(the message is recorded as sent by hand). ClientOS never fills or submits a form, and never
solves a CAPTCHA. If the organization answers by email or phone, paste the answer with
**Paste a reply** on the contact.

## LinkedIn (17C)

Set **LinkedIn profile** on the contact. An approved `linkedin` draft becomes a task with the
profile link; you send it from your own LinkedIn account and mark it done. ClientOS does not
automate LinkedIn (no scraping, no browser automation, no unofficial API): LinkedIn's user
agreement forbids it. When they answer, use **Paste a reply** on the contact (choose LinkedIn):
the reply joins the conversation and is classified and qualified like any other.

## Facebook Messenger and Instagram (17D)

These use the Meta app of WhatsApp (10A): the same app secret signs the webhook, and the same
verify token answers the handshake.

1. Connect the Facebook page (and the Instagram professional account linked to it) to the Meta
   app; request `pages_messaging` and `instagram_manage_messages` (app review is needed for
   pages you do not own as a developer).
2. Set `META_PAGE_ACCESS_TOKEN` (a page token), and add a channel of kind `messenger` with
   provider `meta` and `settings.account_id` = the page id; for Instagram, kind `instagram` with
   `settings.account_id` = the Instagram account id.
3. Subscribe the page's and the Instagram account's `messages` webhook field to
   `https://<api>/webhooks/meta`.

A message from someone no contact has waits under **Messages from unknown senders**; assign it to
the contact and their sender id is stored, so their next messages match. Replies go
automatically only inside the reply window; outside it, or before they ever wrote, the draft
becomes a task to send from the page inbox yourself.

**Not done:** the Meta adapter (`app/integrations/social/meta.py`) is written to the documented
Send API and webhook format but has not run against a real page; that needs a page, the app
review and a token.

## Environment

| Variable | Default | Meaning |
| --- | --- | --- |
| `SMS_DLT_ENTITY_ID` | empty | DLT principal entity id; SMS is blocked without it |
| `SMS_WEBHOOK_SECRET` | empty | Shared secret for `/webhooks/sms/{provider}`; empty refuses all |
| `META_PAGE_ACCESS_TOKEN` | unset | Page token for Messenger and Instagram replies |
| `META_PAGE_ID`, `META_INSTAGRAM_ACCOUNT_ID` | empty | For reference; the channel's `settings.account_id` is what routing uses |
| `META_REPLY_WINDOW_HOURS` | 24 | Replies only within this many hours of their last message |
