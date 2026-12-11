# Email setup (Phase 9)

ClientOS sends email through Amazon SES in production and through Mailpit in development. This
guide covers local testing, the SES account, the DNS records (SPF, DKIM, DMARC), bounce and
complaint webhooks, inbound replies, and warm-up. The code is described in
`docs/ARCHITECTURE.md`, "Email channel (9A-9H)".

Nothing here changes DNS for you: `GET /settings/email-auth` only reads it and reports.

## 1. Development: Mailpit

`make infra-up` starts Mailpit: SMTP on `127.0.0.1:1025`, the inbox at <http://127.0.0.1:8025>.

1. In `backend/.env` allow the addresses you will email (outside production everything else is
   refused, with the reason in the send decision):

   ```
   ALLOWED_RECIPIENTS=@example.in,you@gmail.com
   ```

2. Add an email channel with the `smtp` provider (the defaults point at Mailpit):

   ```
   POST /channels  {"kind": "email", "name": "Outreach", "provider": "smtp",
                    "sender_address": "asha@acme.example", "sender_name": "Asha Verma"}
   ```

3. Run `make worker`. Approve a draft and send it from the campaign page: the `send_email` job
   delivers it and it appears in Mailpit with its footer, unsubscribe link and headers.
4. To test a reply, send one to the message's `Reply-To` address (`asha+<id>@acme.example`)
   through Mailpit's SMTP port, then run `make mail-ingest`. It appears in the organization's
   communications. Mail from addresses we do not know lands in `GET /communications/unmatched`.

## 2. Amazon SES

### 2.1 Use a sending subdomain

Send from a subdomain such as `outreach.acme.example`, not the main domain. Cold outreach then
cannot hurt the reputation of the domain your team uses every day, and the subdomain can receive
replies through SES (section 2.6) without touching your normal mailboxes.

### 2.2 Verify the domain with Easy DKIM

1. SES console, region `ap-south-1` (Mumbai) unless you have a reason to use another; set
   `SES_REGION` to match.
2. *Identities → Create identity → Domain*: `outreach.acme.example`, Easy DKIM, RSA 2048.
3. Add the three CNAME records SES shows:
   `<token>._domainkey.outreach.acme.example → <token>.dkim.amazonses.com`.
4. Put the three tokens in `SES_DKIM_TOKENS=tok1,tok2,tok3` so the checker can verify them.

### 2.3 Custom MAIL FROM (SPF alignment)

In the identity, set a custom MAIL FROM domain, for example `mail.outreach.acme.example`, and
add:

| Type | Name | Value |
|---|---|---|
| MX | `mail.outreach.acme.example` | `10 feedback-smtp.ap-south-1.amazonses.com` |
| TXT | `mail.outreach.acme.example` | `v=spf1 include:amazonses.com ~all` |

### 2.4 DMARC

| Type | Name | Value |
|---|---|---|
| TXT | `_dmarc.outreach.acme.example` | `v=DMARC1; p=none; rua=mailto:dmarc@acme.example` |

Start with `p=none` and read the reports. Once SPF and DKIM pass for all your mail, move to
`p=quarantine`.

Check everything:

```
GET /settings/email-auth?mail_from=mail.outreach.acme.example
```

Every record should be `ok`. `unknown` for DKIM means `SES_DKIM_TOKENS` is not set.

### 2.5 Leave the sandbox, credentials, sending

- New SES accounts are in the sandbox: they can only send to verified addresses, with low limits.
  Request production access (*Account dashboard → Request production access*), describing B2B
  outreach to published business addresses, the opt-out link, and automatic bounce and complaint
  handling. Read the SES acceptable use policy first. Like most providers, AWS restricts
  unsolicited email; this decision is yours to make.
- Create an IAM user or role allowed only `ses:SendEmail` and `ses:SendRawEmail`. Give its keys
  to the backend and worker as `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` (environment only,
  never in a file in the repo).
- `SES_MAX_SEND_RATE` must not exceed the account's per-second rate (shown in the dashboard).
- Change the channel's provider to `ses`, and set `APP_ENV=production`, `PUBLIC_BASE_URL` (the
  backend's public HTTPS URL, used in unsubscribe links) and `EMAIL_FOOTER_ADDRESS`.

### 2.6 Bounces, complaints and deliveries (webhook)

1. SNS: create a topic, for example `clientos-ses-events`.
2. SES: create a configuration set (`SES_CONFIGURATION_SET=outreach`) with an event destination
   on that topic for *Bounce*, *Complaint* and *Delivery*.
3. SNS: add an HTTPS subscription to `https://<backend>/webhooks/email/ses`.
4. Put the topic ARN in `SES_SNS_TOPIC_ARNS` **before** creating the subscription: the backend
   checks the SNS signature, refuses topics not in this list, and then confirms the
   subscription by itself.

Hard bounces suppress the address and mark it invalid; three soft bounces
(`EMAIL_SOFT_BOUNCE_LIMIT`) suppress it; a complaint suppresses the person on every channel and
counts against the campaign.

### 2.7 Inbound replies

Replies go to `<sender>+<message id>@outreach.acme.example`. To read them:

1. SES email receiving is offered only in some regions: check the current list in the SES docs
   and use one of them for receiving (it may differ from the sending region).
2. Add an MX record for `outreach.acme.example` pointing to
   `inbound-smtp.<receiving-region>.amazonaws.com` (priority 10).
3. Create a receipt rule for the domain with an **SNS action**, encoding Base64, on a topic
   subscribed to the same webhook (`/webhooks/email/ses`); add its ARN to `SES_SNS_TOPIC_ARNS`.

The SNS action carries messages up to 150 KB; larger messages arrive without their content and
are skipped (the response says so). Replies with large attachments need an S3 action, which is not
supported yet.

## 3. Warm-up

A new domain has no reputation, so the deliverability gate holds it to a daily cap by day of
sending (`EMAIL_WARMUP_CAPS`, default 20, 40, 80, 150, 300, then 500 a day). Over the first weeks:

- send to your best-qualified, publicly listed contacts first;
- keep the bounce rate under 2% (SES reviews accounts at 5% bounces or 0.1% complaints; the gate
  pauses campaigns at `DELIVERABILITY_BOUNCE_RATE_MAX` and `DELIVERABILITY_COMPLAINT_RATE_MAX`);
- watch `GET /deliverability` daily. A paused campaign shows why on its page; fix the cause
  before resuming.
