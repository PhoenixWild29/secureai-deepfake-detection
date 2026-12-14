# SecureAI Verify

One-tap passkey approval for risky finance actions: payments and vendor bank changes. A requester starts a verification; an enrolled contact approves with Face ID or fingerprint; SecureAI issues a signed evidence record.

Later releases add Twilio callback fallback, Plaid ownership checks, and Slack/email intake. This slice ships the core loop with a console delivery provider.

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
`origin` is `human` or `agent` so a later release can gate AI-initiated actions through the same passkey receipt. The passkey challenge is bound to `sha256(canonical_json(action))`. Evidence is an Ed25519 attestation over that frozen canonical payload. `display_summary` is always derived on the server from the parameters (requesters cannot override the headline). Account numbers are stored only as last-4 plus an HMAC (`VERIFY_ACCOUNT_HMAC_SECRET`, or derived from the attestation key). Revoking a contact cancels its pending requests.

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
2. Create a contact. The console provider returns a copyable `/enroll/{token}` link.
3. Open the link on a device with a platform authenticator (or a browser virtual authenticator) and tap **Create passkey**.

### Request and approve

1. On `/verify`, pick an enrolled contact and create a payment or bank-change request.
2. Copy the `/v/{token}` link from the delivery box.
3. Open it and tap **Approve with passkey**, or **Deny** / **Report fraud**.
4. Back on `/verify`, open **Evidence** or download the PDF once status is `approved`.

## API surface

Authenticated (Clerk / `Bearer dev` / API key), workspace via `X-Org-Id`:

- `POST/GET /v1/verify/contacts`, `GET/DELETE /v1/verify/contacts/{id}`
- `POST/GET /v1/verify/requests`, `GET /v1/verify/requests/{id}`
- `GET /v1/verify/requests/{id}/evidence` and `…/evidence.pdf`

Public, rate-limited:

- `GET/POST /v1/verify/enroll/{token}`, `POST …/options`
- `GET/POST /v1/verify/approve/{token}`, `POST …/options`, `POST …/deny`

Tokens are single-use hashed secrets. Replay after approve/deny returns 404/409. A challenge whose payload digest does not match the stored action is rejected.

## Delivery providers

| `VERIFY_DELIVERY_PROVIDER` | Behavior |
| --- | --- |
| `console` | **Dev only** (`AUTH_MODE=dev`). Returns a copyable link in the API body. Logs a correlation id, never the URL or token. |
| `twilio` | Stub; needs `VERIFY_TWILIO_*` later. Never returns a link. |
| `email` | Stub (clerk-mode default). Needs `VERIFY_EMAIL_FROM` later. Never returns a link. |

Clerk / production mode refuses `console` at boot. Until a real provider ships, `POST /v1/verify/contacts` and `POST /v1/verify/requests` return **503** outside `AUTH_MODE=dev` + `console`.

## Tests

```bash
PYTHONPATH=apps/api python -m pytest \
  apps/api/tests/test_verify.py packages/shared/tests/test_verify_action.py -q
```
