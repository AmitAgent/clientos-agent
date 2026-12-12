# WhatsApp setup (Phase 10)

ClientOS uses the official WhatsApp Business Platform through Meta's Cloud API. This guide covers
the Meta account, the phone number, the access token, the webhook (including a tunnel for local
testing), templates and their cost, and the opt-in rules the app enforces. The code is described in
`docs/ARCHITECTURE.md`, "WhatsApp channel (10A-10D)".

Unofficial WhatsApp tools (browser automation, modified apps) break WhatsApp's terms and get
numbers banned. ClientOS does not support them.

## 1. What the app will and will not send

- **Business-initiated messages** (you write first, or the person's last message is over 24 hours
  old) must be an **approved template**, and the contact must have **opted in** to WhatsApp
  messages from you. Record the opt-in on the contact (`whatsapp_opt_in`) or as a consent basis of
  consent or existing relationship.
- **Inside the 24-hour service window** (the person wrote to you in the last 24 hours) your draft
  goes as written.
- **No opt-in**: the app does not send. It creates a **task**: you open WhatsApp on your own phone
  with the click-to-chat link (the draft text is filled in), send it if you judge it appropriate,
  and press "I sent it". It is then recorded like any sent message.
- **STOP** (also "unsubscribe", "बंद करो", "band karo", "mat bhejo", an opt-out button, ...)
  suppresses the number on WhatsApp at once and cancels anything queued to it.

## 2. Meta account and phone number

1. Create a Meta Business portfolio at business.facebook.com and complete **business
   verification** (company documents; it can take days). Unverified businesses have low limits.
2. At developers.facebook.com create an app of type **Business** and add the **WhatsApp**
   product. Meta gives you a test number and a temporary token: enough for section 4.
3. Add your real number under *WhatsApp → API Setup → Add phone number*. It must not be in use on
   the WhatsApp or WhatsApp Business app (delete it there first). Set the display name; Meta
   reviews it.
4. Note the **Phone number ID** and the **WhatsApp Business Account ID** from API Setup.

## 3. Credentials

Temporary tokens expire in a day. For a lasting one:

1. *Business settings → Users → System users*: add a system user (admin).
2. Assign it your app and the WhatsApp account, then **Generate token** with the permissions
   `whatsapp_business_messaging` and `whatsapp_business_management`.
3. *App settings → Basic*: copy the **App secret**.

Set these in the backend's environment (never in a file in the repo):

```
WHATSAPP_ACCESS_TOKEN=<system user token>
WHATSAPP_APP_SECRET=<app secret>
WHATSAPP_VERIFY_TOKEN=<any long random string you choose>
WHATSAPP_PHONE_NUMBER_ID=<phone number id>
WHATSAPP_BUSINESS_ACCOUNT_ID=<business account id>
```

Then add the channel:

```
POST /channels  {"kind": "whatsapp", "name": "WhatsApp", "provider": "meta_cloud",
                 "sender_address": "+91 90000 00001", "sender_name": "Asha Verma"}
```

With several numbers, put each channel's id in its settings as `phone_number_id`.

## 4. Webhook (and a tunnel for local testing)

Meta must reach `https://<backend>/webhooks/whatsapp` over HTTPS. Locally, open a tunnel to the
backend, for example:

```
cloudflared tunnel --url http://127.0.0.1:8000
# or: ngrok http 8000
```

1. *WhatsApp → Configuration → Webhook → Edit*: callback URL `https://<tunnel host>/webhooks/whatsapp`,
   verify token = `WHATSAPP_VERIFY_TOKEN`. Meta calls the GET handshake; the app answers only when
   the token matches.
2. Subscribe to the fields **messages** and **message_template_status_update**.
3. Send "hello" from your own phone to the number. It appears in the organization's
   communications if a contact has your number, otherwise in `GET /whatsapp/unmatched`.

Every POST must carry Meta's `X-Hub-Signature-256` made with your app secret; anything else gets
403 and changes nothing. Without `WHATSAPP_APP_SECRET` the webhook refuses every POST.

Outside production, messages go only to numbers in `ALLOWED_RECIPIENTS`, for example
`ALLOWED_RECIPIENTS=@example.in,+919876543210`. Meta's test number also only sends to numbers
you add in API Setup.

## 5. Templates

- Submit from the app (`POST /whatsapp/templates`) or in WhatsApp Manager. Names are lowercase
  with `_`; placeholders are `{{1}}`, `{{2}}`, ... with an example value for each. For each
  placeholder choose where the value comes from: `contact_name`, `organization_name`, `city`,
  `sender_name`, `sender_company`, `message` (the draft text on one line) or `custom` (typed
  when choosing the template).
- Meta reviews templates, usually within minutes to a day. Status changes arrive on the webhook;
  `POST /whatsapp/templates/sync` also refreshes the whole list.
- Use the **marketing** category for outreach; picking utility for promotional text gets the
  template recategorized or rejected.
- Choose a template for a draft with `POST /drafts/{id}/whatsapp-template`. The preview shows
  exactly what the person receives; an approved draft goes back to pending approval.

**Cost.** Meta charges for each delivered template message, by category and the recipient's
country; marketing is the most expensive and authentication the cheapest. Messages inside the
service window are free. Rates change: check Meta's current pricing page for India before a
campaign. Each template stores a `cost_note`; edit it with your actual rate
(`PATCH /whatsapp/templates/{id}`).

## 6. Quality and limits

- New numbers can message a limited number of people per day; the limit grows as quality stays
  high and the business is verified (see Meta's messaging limits page for current tiers).
- Blocks and reports lower the number's quality rating; a low rating pauses templates and can
  restrict the number. Send only to people who opted in, keep templates relevant, and honor STOP
  (the app does this automatically).
