# SecureAI Verify

One-tap passkey approval for risky finance actions: payments and vendor bank changes. A requester starts a verification; an enrolled contact approves with Face ID or fingerprint; SecureAI issues a signed compliance evidence receipt. If the passkey step is not completed within a configurable window, a callback fallback can collect a one-time code from the enrolled phone number.

This product records verification evidence for your own compliance workflow. It does **not** claim insurer acceptance, underwriting approval, or any third-party guarantee.

This release adds Plaid ownership checks (stub without keys; `simulated` sandbox stand-in only in `AUTH_MODE=dev`, never `matched`), Slack `/verify` and inbound-email intake (signature + server-side workspace maps; stubs in `AUTH_MODE=dev`), and agent-origin gating (API keys and intake are always `agent`; passkey required; no callback self-approve; creator≠contact). Delivery remains console + `AUTH_MODE=dev` for link SMS/email; callback stays console (dev) or stub — no real dials.

## Versioned action object

Approvals are not hardcoded to payment fields. Each request stores a versioned action:

```json
{
  "version": 1,
  "action_type": "payment",
  "origin": "human",
  "initiator_id": "user_dev",
  "request_id": "vrf_…",
  "parameters": {
    "amount": "12500",
    "currency": "USD",
    "payee": "ACME Corp",
    "account_last4": "9012",
    "account_hash": "…"
  },
  "display_summary": "Pay ACME Corp 12500 USD to account ending 9012"
}
```

`action_type` values exposed in the UI today: `payment`, `bank_change`.  
`origin` is `human` or `agent` so a later release can gate AI-initiated actions through the same passkey receipt. The passkey challenge is bound to `sha256(canonical_json(action))`. `display_summary` is always derived on the server (requesters cannot override it). Mixed-script lookalikes (for example a Cyrillic letter inside a Latin payee name) and brand-skeleton whole-script spoofs like `аррӏе` (Apple) are rejected; genuine names such as `ООО Ромашка`, `КОМАР`, and `ΤΑΧΙ` are allowed. Self-approval is fail-closed: at create the API resolves the requester's verified emails/phones from the Clerk Backend API (`CLERK_SECRET_KEY`, verified addresses only) or the `AUTH_MODE=dev` identity, refuses to create when resolution fails, snapshots the normalized identities on the request, and checks approval against that snapshot. `VERIFY_MEMBER_IDENTITIES` is a dev/test override only and is ignored in Clerk mode. Emails are normalized (lowercase, `+tag` stripped, Gmail dots, trailing-dot / IDNA domain); phones are E.164. Account numbers are stored only as last-4 plus an HMAC (`VERIFY_ACCOUNT_HMAC_SECRET`, or derived from the attestation key). Revoking a contact cancels its pending requests.

## Compliance evidence receipt

Approved requests produce an Ed25519-signed receipt (`secureai.verify.evidence` version 2) that embeds:

- Workspace **procedure** key and version (written verification procedure stored with the workspace)
- **Contact source** (vendor master, prior invoice, manual entry, or other), who enrolled the contact record, and when
- **Vendor confirmation** (contact id, channel `passkey` or `callback`, timestamp)
- **Step timestamps** (request created, enrolled, challenge issued, approved, callback triggered/completed)
- **Passkey audit material** when channel is passkey: `credential_id`, WebAuthn **challenge nonce** (`challenge_b64`), `authenticator_data_sha256`, `client_data_json_sha256`, `rp_id`, `origin`
- Optional **callback_fallback** record when the voice path was used
- Signature over the canonical JSON payload

Verify a receipt without a session:

```bash
curl -s -X POST http://localhost:8000/v1/verify/receipts/verify \
  -H 'content-type: application/json' \
  -d '{"payload":"<exact payload string>","signature":"<base64>","key_id":"v1"}'
```

Or with the CLI (public key from `GET /v1/attestations/keys`):

```bash
PYTHONPATH=apps/api python -m app.verify_receipt_cli \
  --payload-file evidence.payload.txt \
  --signature "$SIG" \
  --public-key-file attestation.pub.pem \
  --key-id v1
```

## Local setup

1. Postgres and Redis (see `AGENTS.md`).
2. API with attestation enabled (required to complete approve and download evidence):

```bash
source .venv/bin/activate
export AUTH_MODE=dev
export DEV_AUTH_SUBJECT=user_dev
export DATABASE_URL=postgresql+psycopg://secureai:secureai@127.0.0.1:5432/secureai
export REDIS_URL=redis://127.0.0.1:6379/0
export STORAGE_BACKEND=filesystem
export MEDIA_ROOT=/var/lib/secureai/media
export CORS_ORIGINS=http://localhost:3000
export PUBLIC_APP_URL=http://localhost:3000
export VERIFY_DELIVERY_PROVIDER=console
export VERIFY_CALLBACK_PROVIDER=console
export VERIFY_CALLBACK_FALLBACK_SECONDS=900
# Optional behind Railway / a reverse proxy so public rate limits key on the real client:
# export TRUSTED_PROXY_IPS=10.0.0.0/8
export ATTESTATION_PRIVATE_KEY="$(python -c 'from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey; from cryptography.hazmat.primitives import serialization; print(Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode())')"
mkdir -p "$MEDIA_ROOT"
cd apps/api
uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000
```

3. Web:

```bash
cd apps/web
NEXT_PUBLIC_AUTH_MODE=dev NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev
```

## Flows

### Enroll a contact

1. Open `http://localhost:3000/verify` and select a workspace (create one under Billing if needed).
2. Create a contact (optionally set `contact_source`). The console provider returns a copyable `/enroll/{token}` link.
3. Open the link on a device with a platform authenticator (or a browser virtual authenticator) and tap **Create passkey**.

### Request and approve

1. On `/verify`, pick an enrolled contact and create a payment or bank-change request.
2. Copy the `/v/{token}` link from the delivery box.
3. Open it and tap **Approve with passkey**, or **Deny** / **Report fraud**.
4. Back on `/verify`, open **Evidence** or download the PDF once status is `approved`.

### Callback fallback

If passkey approval is not completed within `VERIFY_CALLBACK_FALLBACK_SECONDS` (default 900):

1. Arm the fallback explicitly — never from `GET /v1/verify/approve/{token}`:
   - `POST /v1/verify/approve/{token}/callback/trigger`, or
   - cron / worker: `PYTHONPATH=apps/api python -m app.verify_callback_cli --once`, or
   - `python -m worker --verify-callbacks-once` (same sweep; schedule separately from the detection poll).
2. The enrolled phone is called via the configured provider. This slice ships **console** (`AUTH_MODE=dev` only; returns the code in the API body, never logs it) and **stub** (marks `callback_status=skipped`, stores no code).
3. `POST /v1/verify/approve/{token}/callback` with `{"code":"……"}` completes approval and records the fallback on the evidence receipt. Five wrong guesses burn the code (`failed`); at most three trigger/re-trigger arms per request.

## API surface

Authenticated (Clerk / `Bearer dev` / API key), workspace via `X-Org-Id`:

- `POST/GET /v1/verify/contacts`, `GET/DELETE /v1/verify/contacts/{id}`
- `PUT/GET /v1/verify/procedures` (active procedure; `PUT` bumps version)
- `POST/GET /v1/verify/requests`, `GET /v1/verify/requests/{id}`
- `GET /v1/verify/requests/{id}/evidence` and `…/evidence.pdf`

Public, rate-limited (client IP behind `TRUSTED_PROXY_IPS`, plus token-hash prefix):

- `GET/POST /v1/verify/enroll/{token}`, `POST …/options`
- `GET/POST /v1/verify/approve/{token}`, `POST …/options`, `POST …/deny`
- `POST /v1/verify/approve/{token}/callback/trigger`, `POST …/callback`
- `POST /v1/verify/receipts/verify` (requires evidence `type` + known version + recomputed `action_payload_sha256`)
- `POST /v1/verify/integrations/slack/commands`, `POST /v1/verify/integrations/email/inbound`

Tokens are single-use hashed secrets. Replay after approve/deny returns 404/409. A challenge whose payload digest does not match the stored action is rejected. WebAuthn `rpId` / origin come from `PUBLIC_APP_URL` only (not from `CORS_ORIGINS`). Agent-origin requests need human passkey approval and cannot complete via callback.

## Delivery and callback providers

| Env | Values | Behavior |
| --- | --- | --- |
| `VERIFY_DELIVERY_PROVIDER` | `console` / `twilio` / `email` | Link delivery. `console` is **dev only**. `email` uses Gmail API and/or SMTP (see transport). |
| `VERIFY_EMAIL_FROM` | address | From header / Gmail mailbox (e.g. `hello@secureai.dev`). |
| `VERIFY_EMAIL_TRANSPORT` | `auto` / `gmail_api` / `smtp` | Default `auto`: prefer Gmail API when OAuth vars are set, else SMTP. Use `gmail_api` on Railway Hobby (outbound SMTP blocked). |
| `VERIFY_GMAIL_CLIENT_ID` / `VERIFY_GMAIL_CLIENT_SECRET` / `VERIFY_GMAIL_REFRESH_TOKEN` | OAuth | Gmail API over HTTPS. Refresh token for the `VERIFY_EMAIL_FROM` mailbox with `gmail.send`. Never commit values. |
| `VERIFY_GMAIL_TOKEN_URI` / `VERIFY_GMAIL_API_BASE` | URLs | Optional overrides; defaults are Google's token endpoint and `https://gmail.googleapis.com`. |
| `VERIFY_SMTP_HOST` / `PORT` / `USERNAME` / `PASSWORD` | SMTP relay | Where SMTP is allowed (local / Railway Pro). Credentials are not committed. |
| `VERIFY_SMTP_USE_TLS` / `VERIFY_SMTP_USE_SSL` | bool | STARTTLS (default true) or SMTP_SSL (port 465). |
| `VERIFY_CALLBACK_PROVIDER` | `console` / `stub` | Voice fallback. `console` is **dev only** and may return the OTP in the API body. Never logs codes or links. |
| `VERIFY_CALLBACK_FALLBACK_SECONDS` | default `900` | Passkey window before callback is allowed. |
| `PLAID_CLIENT_ID` / `PLAID_SECRET` | sandbox keys | Bank-change ownership. Empty → stub (fail-closed unless `plaid_override`). |
| `PLAID_ENV` | `sandbox` / `development` / `production` | Stand-in only for sandbox/development + `AUTH_MODE=dev`; status is `simulated`, never `matched`. |
| `SLACK_SIGNING_SECRET` + `SLACK_TEAM_ORG_MAP` / `SLACK_USER_MEMBER_MAP` / `SLACK_USER_CONTACT_MAP` | Slack | `/verify` slash command. Maps `team_id`/`user_id`; empty secret → stub, `AUTH_MODE=dev` only. Returns Slack `text` (200). |
| `EMAIL_INBOUND_*` | HMAC + address/sender maps | Per-org intake address, DKIM pass with PSL organizational-domain alignment via bundled `publicsuffixlist` (private suffixes honored; no runtime download), or DMARC pass; sender allow-list; Message-ID dedupe; timestamped HMAC. Failed creates release the dedupe key. |
| `CLERK_SECRET_KEY` | Clerk Backend API | Required in `AUTH_MODE=clerk` to resolve verified emails/phones at Verify create. |
| `VERIFY_MEMBER_IDENTITIES` | JSON map | `AUTH_MODE=dev` / tests only. Ignored in Clerk mode. |
| `TRUSTED_PROXY_IPS` | CIDRs / IPs | When the TCP peer matches, public limits walk `X-Forwarded-For` right-to-left and use the first untrusted hop. Empty keeps peer-only keys. |

Clerk / production mode refuses `console` delivery and callback at boot. Authenticated `POST /v1/verify/contacts` and `POST /v1/verify/requests`, plus signed Slack (`SLACK_SIGNING_SECRET` + team/member maps) and inbound-email intake, may create while `AUTH_MODE=clerk` when `VERIFY_DELIVERY_PROVIDER` is `email` or `twilio`. Email delivery prefers the Gmail API over HTTPS (`VERIFY_EMAIL_FROM` + `VERIFY_GMAIL_*`) so it works on Railway Hobby without a plan upgrade; SMTP (`VERIFY_SMTP_*`) remains available where outbound ports are allowed. Without a transport the create still succeeds with `delivery.status=not_configured`, and the link is never returned to the requester. Twilio SMS stays a stub (paid From number). Intake still requires `CLERK_SECRET_KEY` so requester identities resolve fail-closed. Contact selection uses `contact:vct_…` in the slash-command text or `SLACK_USER_CONTACT_MAP`. Slack replies, inbound-email HTTP responses, and logs never include enrollment `/enroll/{token}` or approver `/v/{token}` links.

### Gmail API setup (Railway Hobby / production)

Railway Free, Trial, and Hobby plans block outbound SMTP (ports 25/465/587). Use HTTPS Gmail API instead. SPF for `secureai.dev` already includes Google (`include:_spf.google.com`), so mail from `hello@secureai.dev` or `sshamber@secureai.dev` stays aligned when sent through Gmail.

1. In Google Cloud Console, create (or reuse) a project, enable **Gmail API**, and create an OAuth client (Desktop app is fine).
2. Authorize the mailbox once with scope `https://www.googleapis.com/auth/gmail.send` and capture a **refresh token** for that mailbox. Do not paste the token into chat, code, or the PR.
3. On Railway `verify-api`, set (names only; values stay in the dashboard):
   - `VERIFY_DELIVERY_PROVIDER=email`
   - `VERIFY_EMAIL_TRANSPORT=gmail_api` (or leave `auto` once Gmail vars are present)
   - `VERIFY_EMAIL_FROM=hello@secureai.dev` (or `sshamber@secureai.dev`)
   - `VERIFY_GMAIL_CLIENT_ID`
   - `VERIFY_GMAIL_CLIENT_SECRET`
   - `VERIFY_GMAIL_REFRESH_TOKEN`
4. Redeploy. Existing `VERIFY_SMTP_*` vars can remain for local SMTP; with `gmail_api` / `auto` + Gmail credentials they are not used for production sends.

## Production hosting

Enrollment and approval links are built on the API only:

- `{PUBLIC_APP_URL}/enroll/{token}` when a contact is created
- `{PUBLIC_APP_URL}/v/{token}` when a Verify request is created (authenticated create and Slack / email intake)

`PUBLIC_APP_URL` defaults to `http://localhost:3000` when unset. Strip any trailing slash. It must be an `http://` or `https://` origin. Passkey registration and assertion use the hostname and origin from `PUBLIC_APP_URL` only (`CORS_ORIGINS` is not an alternate WebAuthn allow-list).

The HTML for those paths is `apps/web` (`app/enroll/[token]`, `app/v/[token]`). The API does not serve those pages. Build and start from `apps/web`:

```bash
cd apps/web
npm ci
npm run build
npm run start
```

Required web env names (values stay out of git; see `apps/web/.env.example`):

| Name | Purpose |
| --- | --- |
| `NEXT_PUBLIC_API_URL` | Public API origin (baked at build time) |
| `NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY` | Optional for public token pages; required for signed-in Guardian |
| `CLERK_SECRET_KEY` | Same as publishable key |
| `NEXT_PUBLIC_CLERK_SIGN_IN_URL` | `/sign-in` |
| `NEXT_PUBLIC_CLERK_SIGN_UP_URL` | `/sign-up` |

Deploy the web app as Railway `verify-web` (root `apps/web`, `npm run build` / `npm run start`) or as a Vercel project with root `apps/web`. Align the API:

| API variable | Production Verify |
| --- | --- |
| `PUBLIC_APP_URL` | `https://verify.secureai.dev` |
| `CORS_ORIGINS` | include `https://verify.secureai.dev` |
| `CLERK_AUTHORIZED_PARTIES` | include that same origin for signed-in calls |

### Dual host on `verify.secureai.dev`

Today the Cloudflare Worker `secureai-site` owns `verify.secureai.dev/*` and serves the waitlist on `/`. Paths `/enroll/*` and `/v/*` must **not** 301 to `/`. Outside this repository (Worker / Cloudflare routing only; do not change `secureai.dev`, `www`, or `/playclock` from Verify work):

1. Keep `/` (and the waitlist `/privacy` if desired) on the Worker.
2. Reverse-proxy (not redirect) `/enroll/*`, `/v/*`, and Next asset paths (`/_next/*`, and any icons the pages load) to the deployed `apps/web` origin (Railway `verify-web` or Vercel).
3. Confirm `PUBLIC_APP_URL` is `https://verify.secureai.dev` so emailed links and WebAuthn match the browser origin.
4. Smoke an enroll link and an approve link until the Next UI loads and a passkey ceremony can start.

## Migrations

- `20261214_0011` — Verify contacts, requests, approval events
- `20261214_0012` — Procedures, contact source, challenge issued-at, callback columns
- `20261214_0013` — `callback_guess_failures` for OTP lockout
- `20261214_0014` — `challenge_nonce_b64` + Plaid ownership columns
- `20261214_0015` — `requester_identities_json` snapshot for fail-closed self-approval (head)

## Tests

```bash
PYTHONPATH=apps/api python -m pytest \
  apps/api/tests/test_verify.py \
  packages/shared/tests/test_verify_action.py \
  packages/shared/tests/test_verify_evidence.py \
  packages/shared/tests/test_proxy.py -q
```
