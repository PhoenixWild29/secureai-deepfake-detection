"""FastAPI entrypoint.

Importing this module does not connect to Postgres or Redis. Run:

    uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import json
import logging
import time
import urllib.request
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.responses import Response

from app.admin_routes import router as admin_router
from app.api_key_routes import router as api_key_router
from app.attestation_routes import router as attestation_router
from app.billing_routes import router as billing_router
from app.migrate import run_migrations
from app.routes import router
from app.stripe_client import StripeBilling
from app.verify_challenges import ChallengeCache, build_challenge_cache
from app.verify_routes import router as verify_router
from app.webhook_routes import router as webhook_router
from secureai_shared.api_keys import ApiKeyStore, MemoryApiKeyStore, PostgresApiKeyStore
from secureai_shared.attestation import (
    AttestationKey,
    AttestationKeyError,
    AttestationStore,
    MemoryAttestationStore,
    PostgresAttestationStore,
    load_attestation_key,
)
from secureai_shared.billing import BillingStore, MemoryBillingStore, PostgresBillingStore
from secureai_shared.limits import RateLimiter, build_limiter
from secureai_shared.reporting import capture_exception, init_error_reporting
from secureai_shared.queue import JobQueue, build_queue
from secureai_shared.settings import Settings, assert_explicit_origins, load_settings
from secureai_shared.storage import FileSystemStorage, S3Storage, build_storage
from secureai_shared.store import JobStore, PostgresJobStore
from secureai_shared.verify_callback import CallbackProvider, build_callback_provider
from secureai_shared.verify_delivery import DeliveryProvider, build_delivery_provider
from secureai_shared.verify_store import MemoryVerifyStore, PostgresVerifyStore, VerifyStore
from secureai_shared.webhook_queue import WebhookQueue, build_webhook_queue
from secureai_shared.webhooks import MemoryWebhookStore, PostgresWebhookStore, WebhookStore

logger = logging.getLogger("secureai.api")


def create_app(
    settings: Settings | None = None,
    store: JobStore | None = None,
    queue: JobQueue | None = None,
    storage: FileSystemStorage | S3Storage | None = None,
    fetch_jwks: Callable[[], dict[str, object]] | None = None,
    limiter: RateLimiter | None = None,
    billing: BillingStore | None = None,
    stripe: StripeBilling | None = None,
    webhooks: WebhookStore | None = None,
    webhook_queue: WebhookQueue | None = None,
    attestations: AttestationStore | None = None,
    api_keys: ApiKeyStore | None = None,
    verify: VerifyStore | None = None,
    verify_delivery: DeliveryProvider | None = None,
    verify_callback: CallbackProvider | None = None,
    verify_challenges: ChallengeCache | None = None,
    verify_plaid: object | None = None,
) -> FastAPI:
    """Build the API. Real Postgres, Redis, and storage are created only when omitted."""

    resolved = settings if settings is not None else load_settings(role="api")
    # Before FastAPI() so the Starlette integration patches ExceptionMiddleware
    # before this app builds it. An empty DSN does not import the SDK.
    init_error_reporting(resolved, service="secureai-api")
    assert_explicit_origins(resolved.cors_origins)
    if resolved.auth_mode == "clerk" and not resolved.clerk_authorized_parties:
        logger.warning(
            "CLERK_AUTHORIZED_PARTIES is empty, so azp is not checked. "
            "Set it on a public API. An empty list is only for local Clerk."
        )

    if store is None:
        run_migrations(resolved.database_url)
        store = PostgresJobStore(resolved.database_url)
    if queue is None:
        queue = build_queue(resolved)
    if storage is None:
        storage = build_storage(resolved)
    if billing is None:
        if isinstance(store, PostgresJobStore):
            billing = PostgresBillingStore(engine=store.engine)
        else:
            billing = MemoryBillingStore()
    _warn_billing(resolved)

    app = FastAPI(
        title="SecureAI API",
        version="0.8.0",
        description=(
            "Detection jobs require a verified Clerk session JWT or a Pro/Team "
            "API key (Authorization: Bearer sai_…). "
            "POST /v1/api-keys mints a key for the personal account or the "
            "workspace in X-Org-Id. The secret is returned once and stored as "
            "a SHA-256 hash. Free plans cannot create or use a key. "
            "A personal key with X-Org-Id uses that workspace plan. "
            "A workspace key can only name its own organization, including "
            "ids in the path or body. "
            "A workspace key is hard-revoked on next use (401) if its minter "
            "is removed or demoted, and promotion does not restore it. "
            "GET /v1/admin/health reports Postgres, Redis, and object storage "
            "for a Clerk session or the dev bearer listed in ADMIN_USER_IDS. "
            "An API key cannot call it. "
            "AUTH_MODE=dev accepts Bearer dev and is a private-workstation "
            "bypass. Do not expose that mode on a public host. "
            "DELETE /v1/jobs/{id} removes the video and the score. "
            "The monthly count stays. "
            "POST /v1/jobs/batch queues several stored objects in one request. "
            "If the queue stops after some ids are accepted, the 202 body "
            "lists those jobs and the ids that did not queue. "
            "GET /v1/jobs/{id}/report downloads a completed job as JSON. "
            "GET /v1/jobs/{id}/report.pdf downloads that report as a PDF "
            "for Pro or Team, or for a dev workstation with unlimited quota. "
            "POST /v1/jobs/{id}/attest signs a completed report. "
            "POST /v1/attestations/verify checks that signature without a session. "
            "Plan quotas apply unless QUOTA_MODE=unlimited. "
            "Workspace owners can register one HTTPS webhook for terminal jobs. "
            "SecureAI Verify enrolls workspace contacts with passkeys, creates "
            "versioned action approvals for payments and bank changes, and issues "
            "signed evidence over the canonical action object."
        ),
    )
    app.state.settings = resolved
    app.state.store = store
    app.state.queue = queue
    app.state.storage = storage
    app.state.limiter = limiter if limiter is not None else build_limiter(resolved)
    if webhooks is None:
        if isinstance(store, PostgresJobStore):
            webhooks = PostgresWebhookStore(engine=store.engine)
        else:
            webhooks = MemoryWebhookStore()
    app.state.billing = billing
    app.state.stripe = stripe if stripe is not None else StripeBilling(resolved)
    app.state.webhooks = webhooks
    app.state.webhook_queue = webhook_queue if webhook_queue is not None else build_webhook_queue(resolved)
    app.state.attestation_key = _attestation_key(resolved)
    if attestations is None:
        if isinstance(store, PostgresJobStore):
            attestations = PostgresAttestationStore(engine=store.engine)
        else:
            attestations = MemoryAttestationStore()
    app.state.attestations = attestations
    if api_keys is None:
        if isinstance(store, PostgresJobStore):
            api_keys = PostgresApiKeyStore(engine=store.engine)
        else:
            api_keys = MemoryApiKeyStore()
    app.state.api_keys = api_keys
    if verify is None:
        if isinstance(store, PostgresJobStore):
            verify = PostgresVerifyStore(engine=store.engine)
        else:
            verify = MemoryVerifyStore()
    app.state.verify = verify
    if verify_delivery is None:
        verify_delivery = build_delivery_provider(
            resolved.verify_delivery_provider,
            twilio_account_sid=resolved.verify_twilio_account_sid,
            twilio_auth_token=resolved.verify_twilio_auth_token,
            twilio_from_number=resolved.verify_twilio_from_number,
            email_from=resolved.verify_email_from,
            email_transport=resolved.verify_email_transport,
            smtp_host=resolved.verify_smtp_host,
            smtp_port=resolved.verify_smtp_port,
            smtp_username=resolved.verify_smtp_username,
            smtp_password=resolved.verify_smtp_password,
            smtp_use_tls=resolved.verify_smtp_use_tls,
            smtp_use_ssl=resolved.verify_smtp_use_ssl,
            gmail_client_id=resolved.verify_gmail_client_id,
            gmail_client_secret=resolved.verify_gmail_client_secret,
            gmail_refresh_token=resolved.verify_gmail_refresh_token,
            gmail_token_uri=resolved.verify_gmail_token_uri,
            gmail_api_base=resolved.verify_gmail_api_base,
        )
    app.state.verify_delivery = verify_delivery
    if verify_callback is None:
        verify_callback = build_callback_provider(resolved.verify_callback_provider)
    app.state.verify_callback = verify_callback
    if verify_plaid is None:
        from secureai_shared.verify_plaid import build_plaid_ownership_provider

        verify_plaid = build_plaid_ownership_provider(
            client_id=resolved.plaid_client_id,
            secret=resolved.plaid_secret,
            env=resolved.plaid_env,
            auth_mode=resolved.auth_mode,
        )
    app.state.verify_plaid = verify_plaid
    if verify_challenges is None:
        verify_challenges = build_challenge_cache(
            redis_url=resolved.redis_url,
            queue_backend=resolved.queue_backend,
            queue_key=resolved.queue_key,
        )
    app.state.verify_challenges = verify_challenges
    app.state.fetch_jwks = fetch_jwks or _jwks_fetcher(resolved)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved.cors_origins),
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Org-Id"],
        expose_headers=["X-Has-More"],
    )
    app.include_router(router)
    app.include_router(api_key_router)
    app.include_router(admin_router)
    app.include_router(billing_router)
    app.include_router(webhook_router)
    app.include_router(attestation_router)
    app.include_router(verify_router)
    app.add_exception_handler(Exception, _unhandled_exception)
    return app


async def _unhandled_exception(request: Request, exc: Exception) -> Response:
    """Capture bugs that are not ``HTTPException``.

    FastAPI registers ``HTTPException`` on its own and matches that class
    before ``Exception``, so this function does not see deliberate 4xx or
    5xx responses.
    """

    del request
    capture_exception(exc)
    # The type only. The message can hold a token, and the server already logs the traceback.
    logger.error("unhandled error type=%s", type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Internal Server Error"})


def _attestation_key(settings: Settings) -> AttestationKey | None:
    if not settings.attestation_private_key:
        return None
    try:
        return load_attestation_key(settings.attestation_private_key, settings.attestation_key_id)
    except AttestationKeyError as exc:
        raise RuntimeError(str(exc)) from exc


def _warn_billing(settings: Settings) -> None:
    if not settings.stripe_secret_key:
        if settings.quota_mode == "unlimited":
            logger.warning(
                "STRIPE_SECRET_KEY is empty and quotas are unlimited. "
                "Set STRIPE_SECRET_KEY for Checkout, or QUOTA_MODE=enforce to apply the free trial."
            )
        else:
            logger.warning(
                "STRIPE_SECRET_KEY is empty. Checkout and the Customer Portal are disabled. "
                "Callers stay on the free trial quota."
            )
        return
    if not settings.stripe_webhook_secret:
        logger.warning(
            "STRIPE_WEBHOOK_SECRET is empty. Checkout can start, but subscription "
            "updates will be rejected until the webhook secret is set."
        )


def _jwks_fetcher(settings: Settings) -> Callable[[], dict[str, object]]:
    cache: dict[str, object] = {"expires": 0.0, "body": None}

    def load(*, force: bool) -> dict[str, object]:
        now = time.time()
        body = cache["body"]
        if not force and isinstance(body, dict) and now < float(cache["expires"]):
            return body
        url = settings.clerk_jwks_url or f"{settings.clerk_issuer}/.well-known/jwks.json"
        with urllib.request.urlopen(url, timeout=5) as response:
            payload = json.load(response)
        if not isinstance(payload, dict):
            raise RuntimeError("JWKS payload was not an object")
        cache["body"] = payload
        cache["expires"] = now + 600
        logger.info("refreshed clerk jwks")
        return payload

    def fetch() -> dict[str, object]:
        return load(force=False)

    def refresh() -> dict[str, object]:
        return load(force=True)

    fetch.refresh = refresh  # type: ignore[attr-defined]
    return fetch
