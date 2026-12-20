"""Runtime settings. Secrets come from the environment, never from the repo."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from secureai_shared.attestation import AttestationKeyError, load_attestation_key, normalize_pem, validate_key_id
from secureai_shared.proxy import parse_trusted_proxies


def _csv(value: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in value.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    auth_mode: str
    clerk_issuer: str
    clerk_jwks_url: str
    clerk_authorized_parties: tuple[str, ...]
    database_url: str
    redis_url: str
    queue_backend: str
    queue_key: str
    storage_backend: str
    media_root: str
    s3_endpoint: str
    s3_bucket: str
    s3_access_key_id: str
    s3_secret_access_key: str
    s3_region: str
    cors_origins: tuple[str, ...]
    dev_subject: str
    max_upload_bytes: int
    detector_timeout_seconds: float = 60.0
    stuck_job_seconds: float = 180.0
    job_max_attempts: int = 3
    rate_limit_jobs: int = 30
    rate_limit_uploads: int = 60
    rate_limit_window_seconds: int = 60
    s3_auto_create_bucket: bool = False
    stripe_secret_key: str = ""
    stripe_webhook_secret: str = ""
    stripe_price_pro: str = ""
    stripe_price_team: str = ""
    public_app_url: str = "http://localhost:3000"
    quota_mode: str = "enforce"
    quota_free: int = 10
    quota_pro: int = 500
    quota_team: int = 2000
    seat_limit_free: int = 3
    seat_limit_team: int = 25
    webhook_max_attempts: int = 5
    webhook_timeout_seconds: float = 10.0
    attestation_private_key: str = ""
    attestation_key_id: str = "v1"
    rate_limit_attestations: int = 60
    rate_limit_api_keys: int = 10
    rate_limit_verify: int = 60
    rate_limit_verify_public: int = 30
    verify_delivery_provider: str = "console"
    verify_twilio_account_sid: str = ""
    verify_twilio_auth_token: str = ""
    verify_twilio_from_number: str = ""
    verify_email_from: str = ""
    verify_email_transport: str = "auto"
    verify_smtp_host: str = ""
    verify_smtp_port: int = 587
    verify_smtp_username: str = ""
    verify_smtp_password: str = ""
    verify_smtp_use_tls: bool = True
    verify_smtp_use_ssl: bool = False
    verify_gmail_client_id: str = ""
    verify_gmail_client_secret: str = ""
    verify_gmail_refresh_token: str = ""
    verify_gmail_token_uri: str = "https://oauth2.googleapis.com/token"
    verify_gmail_api_base: str = "https://gmail.googleapis.com"
    verify_account_hmac_secret: str = ""
    verify_callback_provider: str = "stub"
    verify_callback_fallback_seconds: int = 900
    plaid_client_id: str = ""
    plaid_secret: str = ""
    plaid_env: str = "sandbox"
    slack_signing_secret: str = ""
    slack_team_org_map: str = ""
    slack_user_member_map: str = ""
    slack_user_contact_map: str = ""
    email_inbound_webhook_secret: str = ""
    email_inbound_address_org_map: str = ""
    email_inbound_sender_member_map: str = ""
    email_inbound_sender_contact_map: str = ""
    email_inbound_org_secrets: str = ""
    verify_member_identities: str = ""
    clerk_secret_key: str = ""
    trusted_proxy_ips: tuple[str, ...] = ()
    sentry_dsn: str = ""
    sentry_environment: str = ""
    admin_user_ids: tuple[str, ...] = ()


def assert_explicit_origins(origins: tuple[str, ...]) -> None:
    """Reject wildcard CORS. Job routes send Authorization, so * is not safe."""

    if "*" in origins:
        raise RuntimeError(
            "CORS_ORIGINS=* is not allowed. List explicit origins, for example "
            "http://localhost:3000. Do not use a wildcard on a deployed API."
        )


def load_settings(
    environ: Mapping[str, str] | None = None,
    *,
    role: str = "api",
) -> Settings:
    """Load settings.

    The API defaults to Clerk and refuses to boot without CLERK_ISSUER.
    AUTH_MODE=dev is a workstation bypass. The worker does not check JWTs,
    so it does not require CLERK_ISSUER.
    """

    env = os.environ if environ is None else environ
    if role not in {"api", "worker"}:
        raise RuntimeError(f"Unknown settings role {role!r}")

    auth_mode = env.get("AUTH_MODE", "clerk").strip().lower() or "clerk"
    if auth_mode not in {"clerk", "dev"}:
        raise RuntimeError("AUTH_MODE must be 'clerk' or 'dev'")

    issuer = env.get("CLERK_ISSUER", "").strip().rstrip("/")
    if role == "api" and auth_mode == "clerk" and not issuer:
        raise RuntimeError(
            "Job routes require a verified Clerk JWT. Set CLERK_ISSUER to the "
            "Clerk Frontend API origin (https://<slug>.clerk.accounts.dev) or "
            "set AUTH_MODE=dev only on a private workstation. Do not expose "
            "AUTH_MODE=dev on a public host."
        )

    origins = _csv(env.get("CORS_ORIGINS", "http://localhost:3000"))
    if not origins:
        origins = ("http://localhost:3000",)
    assert_explicit_origins(origins)

    queue_backend = env.get("QUEUE_BACKEND", "redis").strip().lower() or "redis"
    if queue_backend not in {"redis", "memory"}:
        raise RuntimeError("QUEUE_BACKEND must be 'redis' or 'memory'")
    redis_url = env.get("REDIS_URL", "").strip()
    if queue_backend == "redis" and not redis_url:
        raise RuntimeError("QUEUE_BACKEND=redis requires REDIS_URL")

    database_url = env.get("DATABASE_URL", "").strip()
    if not database_url:
        raise RuntimeError("DATABASE_URL is required")

    storage_backend = env.get("STORAGE_BACKEND", "filesystem").strip().lower() or "filesystem"
    if storage_backend not in {"filesystem", "s3"}:
        raise RuntimeError("STORAGE_BACKEND must be 'filesystem' or 's3'")

    s3_bucket = env.get("S3_BUCKET", "").strip()
    s3_key = env.get("S3_ACCESS_KEY_ID", "").strip()
    s3_secret = env.get("S3_SECRET_ACCESS_KEY", "").strip()
    if storage_backend == "s3" and not (s3_bucket and s3_key and s3_secret):
        raise RuntimeError(
            "STORAGE_BACKEND=s3 requires S3_BUCKET, S3_ACCESS_KEY_ID, and S3_SECRET_ACCESS_KEY"
        )

    detector_timeout = _positive_float(env, "DETECTOR_TIMEOUT_SECONDS", 60.0)
    stuck_after = _positive_float(env, "STUCK_JOB_SECONDS", 180.0)
    if stuck_after <= detector_timeout:
        raise RuntimeError(
            "STUCK_JOB_SECONDS must be greater than DETECTOR_TIMEOUT_SECONDS "
            "so a live detection is not swept as abandoned"
        )
    max_attempts = _positive_int(env, "JOB_MAX_ATTEMPTS", 3)
    rate_jobs = _nonnegative_int(env, "RATE_LIMIT_JOBS", 30)
    rate_uploads = _nonnegative_int(env, "RATE_LIMIT_UPLOADS", 60)
    rate_window = _positive_int(env, "RATE_LIMIT_WINDOW_SECONDS", 60)
    auto_create = env.get("S3_AUTO_CREATE_BUCKET", "false").strip().lower() in {
        "1",
        "true",
        "yes",
    }

    try:
        attestation_pem = normalize_pem(env.get("ATTESTATION_PRIVATE_KEY", ""))
        attestation_key_id = validate_key_id(env.get("ATTESTATION_KEY_ID", ""))
        if attestation_pem:
            load_attestation_key(attestation_pem, attestation_key_id)
    except AttestationKeyError as exc:
        raise RuntimeError(str(exc)) from exc

    stripe_secret = env.get("STRIPE_SECRET_KEY", "").strip()
    public_app = env.get("PUBLIC_APP_URL", "http://localhost:3000").strip().rstrip("/")
    public_app = public_app or "http://localhost:3000"
    if not public_app.startswith(("http://", "https://")):
        raise RuntimeError("PUBLIC_APP_URL must be an http(s) origin")

    return Settings(
        auth_mode=auth_mode,
        clerk_issuer=issuer,
        clerk_jwks_url=env.get("CLERK_JWKS_URL", "").strip(),
        clerk_authorized_parties=_csv(env.get("CLERK_AUTHORIZED_PARTIES", "")),
        database_url=database_url,
        redis_url=redis_url,
        queue_backend=queue_backend,
        queue_key=env.get("QUEUE_KEY", "secureai:jobs").strip() or "secureai:jobs",
        storage_backend=storage_backend,
        media_root=env.get("MEDIA_ROOT", ".media").strip() or ".media",
        s3_endpoint=env.get("S3_ENDPOINT", "").strip(),
        s3_bucket=s3_bucket,
        s3_access_key_id=s3_key,
        s3_secret_access_key=s3_secret,
        s3_region=env.get("S3_REGION", "us-east-1").strip() or "us-east-1",
        cors_origins=origins,
        dev_subject=env.get("DEV_AUTH_SUBJECT", "user_dev").strip() or "user_dev",
        max_upload_bytes=50_000_000,
        detector_timeout_seconds=detector_timeout,
        stuck_job_seconds=stuck_after,
        job_max_attempts=max_attempts,
        rate_limit_jobs=rate_jobs,
        rate_limit_uploads=rate_uploads,
        rate_limit_window_seconds=rate_window,
        s3_auto_create_bucket=auto_create,
        stripe_secret_key=stripe_secret,
        stripe_webhook_secret=env.get("STRIPE_WEBHOOK_SECRET", "").strip(),
        stripe_price_pro=env.get("STRIPE_PRICE_PRO", "").strip(),
        stripe_price_team=env.get("STRIPE_PRICE_TEAM", "").strip(),
        public_app_url=public_app,
        quota_mode=_quota_mode(env, auth_mode, stripe_secret),
        quota_free=_positive_int(env, "QUOTA_FREE", 10),
        quota_pro=_positive_int(env, "QUOTA_PRO", 500),
        quota_team=_positive_int(env, "QUOTA_TEAM", 2000),
        seat_limit_free=_positive_int(env, "SEAT_LIMIT_FREE", 3),
        seat_limit_team=_positive_int(env, "SEAT_LIMIT_TEAM", 25),
        webhook_max_attempts=_bounded_int(env, "WEBHOOK_MAX_ATTEMPTS", 5, upper=10),
        webhook_timeout_seconds=_bounded_float(env, "WEBHOOK_TIMEOUT_SECONDS", 10.0, upper=30.0),
        attestation_private_key=attestation_pem,
        attestation_key_id=attestation_key_id,
        rate_limit_attestations=_nonnegative_int(env, "RATE_LIMIT_ATTESTATIONS", 60),
        rate_limit_api_keys=_nonnegative_int(env, "RATE_LIMIT_API_KEYS", 10),
        rate_limit_verify=_nonnegative_int(env, "RATE_LIMIT_VERIFY", 60),
        rate_limit_verify_public=_nonnegative_int(env, "RATE_LIMIT_VERIFY_PUBLIC", 30),
        verify_delivery_provider=_verify_delivery_provider(env, auth_mode=auth_mode),
        verify_twilio_account_sid=env.get("VERIFY_TWILIO_ACCOUNT_SID", "").strip(),
        verify_twilio_auth_token=env.get("VERIFY_TWILIO_AUTH_TOKEN", "").strip(),
        verify_twilio_from_number=env.get("VERIFY_TWILIO_FROM_NUMBER", "").strip(),
        verify_email_from=env.get("VERIFY_EMAIL_FROM", "").strip(),
        verify_email_transport=_verify_email_transport(env),
        verify_smtp_host=env.get("VERIFY_SMTP_HOST", "").strip(),
        verify_smtp_port=_smtp_port(env),
        verify_smtp_username=env.get("VERIFY_SMTP_USERNAME", "").strip(),
        verify_smtp_password=env.get("VERIFY_SMTP_PASSWORD", "").strip(),
        verify_smtp_use_tls=_env_bool(env, "VERIFY_SMTP_USE_TLS", True),
        verify_smtp_use_ssl=_env_bool(env, "VERIFY_SMTP_USE_SSL", False),
        verify_gmail_client_id=env.get("VERIFY_GMAIL_CLIENT_ID", "").strip(),
        verify_gmail_client_secret=env.get("VERIFY_GMAIL_CLIENT_SECRET", "").strip(),
        verify_gmail_refresh_token=env.get("VERIFY_GMAIL_REFRESH_TOKEN", "").strip(),
        verify_gmail_token_uri=(
            env.get("VERIFY_GMAIL_TOKEN_URI", "").strip()
            or "https://oauth2.googleapis.com/token"
        ),
        verify_gmail_api_base=(
            env.get("VERIFY_GMAIL_API_BASE", "").strip()
            or "https://gmail.googleapis.com"
        ),
        verify_account_hmac_secret=_verify_account_hmac_secret(
            env,
            auth_mode=auth_mode,
            attestation_pem=attestation_pem,
        ),
        verify_callback_provider=_verify_callback_provider(env, auth_mode=auth_mode),
        verify_callback_fallback_seconds=_positive_int(env, "VERIFY_CALLBACK_FALLBACK_SECONDS", 900),
        plaid_client_id=env.get("PLAID_CLIENT_ID", "").strip(),
        plaid_secret=env.get("PLAID_SECRET", "").strip(),
        plaid_env=_plaid_env(env),
        slack_signing_secret=env.get("SLACK_SIGNING_SECRET", "").strip(),
        slack_team_org_map=env.get("SLACK_TEAM_ORG_MAP", "").strip(),
        slack_user_member_map=env.get("SLACK_USER_MEMBER_MAP", "").strip(),
        slack_user_contact_map=env.get("SLACK_USER_CONTACT_MAP", "").strip(),
        email_inbound_webhook_secret=env.get("EMAIL_INBOUND_WEBHOOK_SECRET", "").strip(),
        email_inbound_address_org_map=env.get("EMAIL_INBOUND_ADDRESS_ORG_MAP", "").strip(),
        email_inbound_sender_member_map=env.get(
            "EMAIL_INBOUND_SENDER_MEMBER_MAP", ""
        ).strip(),
        email_inbound_sender_contact_map=env.get(
            "EMAIL_INBOUND_SENDER_CONTACT_MAP", ""
        ).strip(),
        email_inbound_org_secrets=env.get("EMAIL_INBOUND_ORG_SECRETS", "").strip(),
        verify_member_identities=env.get("VERIFY_MEMBER_IDENTITIES", "").strip(),
        clerk_secret_key=env.get("CLERK_SECRET_KEY", "").strip(),
        trusted_proxy_ips=_trusted_proxy_ips(env),
        sentry_dsn=env.get("SENTRY_DSN", "").strip(),
        sentry_environment=env.get("SENTRY_ENVIRONMENT", "").strip(),
        admin_user_ids=_csv(env.get("ADMIN_USER_IDS", "")),
    )


def _plaid_env(env: Mapping[str, str]) -> str:
    """Accept sandbox | development | production.

    Live Auth/Identity is not shipped: ``production`` boots, but the ownership
    provider stays on the stub until a real Plaid comparison exists.
    """

    value = env.get("PLAID_ENV", "sandbox").strip().lower() or "sandbox"
    if value not in {"sandbox", "development", "production"}:
        raise RuntimeError(
            "PLAID_ENV must be 'sandbox', 'development', or 'production'. "
            "Only sandbox/development run the local stand-in (AUTH_MODE=dev); "
            "production uses the stub until live Plaid ownership ships."
        )
    return value


def _smtp_port(env: Mapping[str, str]) -> int:
    raw = env.get("VERIFY_SMTP_PORT", "587").strip() or "587"
    try:
        port = int(raw)
    except ValueError as exc:
        raise RuntimeError("VERIFY_SMTP_PORT must be an integer") from exc
    if not (1 <= port <= 65535):
        raise RuntimeError("VERIFY_SMTP_PORT must be between 1 and 65535")
    return port


def _env_bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    raw = env.get(key)
    if raw is None or not str(raw).strip():
        return default
    value = str(raw).strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(f"{key} must be a boolean (true/false)")


def _verify_delivery_provider(env: Mapping[str, str], *, auth_mode: str) -> str:
    """Resolve delivery provider.

    ``console`` returns copyable links and is only valid with ``AUTH_MODE=dev``.
    Clerk / production boots default to ``email`` (Gmail API or SMTP when
    configured) so unset env does not silently hand approver links to requesters.
    """

    default = "console" if auth_mode == "dev" else "email"
    value = env.get("VERIFY_DELIVERY_PROVIDER", default).strip().lower() or default
    if value not in {"console", "twilio", "email"}:
        raise RuntimeError("VERIFY_DELIVERY_PROVIDER must be 'console', 'twilio', or 'email'")
    if value == "console" and auth_mode != "dev":
        raise RuntimeError(
            "VERIFY_DELIVERY_PROVIDER=console is only allowed when AUTH_MODE=dev. "
            "Set email (Gmail API or SMTP) or twilio for clerk mode."
        )
    return value


def _verify_email_transport(env: Mapping[str, str]) -> str:
    """Resolve email transport: auto | gmail_api | smtp.

    ``auto`` prefers Gmail API OAuth when configured (HTTPS; works on Railway
    Hobby), otherwise SMTP. Explicit ``gmail_api`` is the production path when
    outbound SMTP is blocked.
    """

    value = env.get("VERIFY_EMAIL_TRANSPORT", "auto").strip().lower() or "auto"
    if value not in {"auto", "gmail_api", "smtp"}:
        raise RuntimeError(
            "VERIFY_EMAIL_TRANSPORT must be 'auto', 'gmail_api', or 'smtp'"
        )
    return value


def _verify_callback_provider(env: Mapping[str, str], *, auth_mode: str) -> str:
    """Resolve voice callback fallback provider.

    ``console`` returns the one-time code to the API in ``AUTH_MODE=dev`` only.
    Clerk / production defaults to ``stub`` (never dials, never returns a code).
    """

    default = "console" if auth_mode == "dev" else "stub"
    value = env.get("VERIFY_CALLBACK_PROVIDER", default).strip().lower() or default
    if value not in {"console", "stub"}:
        raise RuntimeError("VERIFY_CALLBACK_PROVIDER must be 'console' or 'stub'")
    if value == "console" and auth_mode != "dev":
        raise RuntimeError(
            "VERIFY_CALLBACK_PROVIDER=console is only allowed when AUTH_MODE=dev. "
            "Use stub until a production voice provider ships."
        )
    return value


def _trusted_proxy_ips(env: Mapping[str, str]) -> tuple[str, ...]:
    raw = env.get("TRUSTED_PROXY_IPS", "").strip()
    if not raw:
        return ()
    # Validate parse at boot; store the original tokens for Settings.
    parse_trusted_proxies(raw)
    return _csv(raw)


def _verify_account_hmac_secret(
    env: Mapping[str, str],
    *,
    auth_mode: str,
    attestation_pem: str,
) -> str:
    """Pepper for account_hash. Prefer VERIFY_ACCOUNT_HMAC_SECRET.

    Empty is allowed at boot (Verify create then fails with a clear error).
    Dev without an attestation key gets a fixed local pepper.
    """

    import hashlib

    explicit = env.get("VERIFY_ACCOUNT_HMAC_SECRET", "").strip()
    if explicit:
        return explicit
    if attestation_pem:
        return hashlib.sha256(b"secureai-verify-hmac:" + attestation_pem.encode("utf-8")).hexdigest()
    if auth_mode == "dev":
        return "secureai-verify-dev-hmac"
    return ""


def _quota_mode(env: Mapping[str, str], auth_mode: str, stripe_secret: str) -> str:
    """Dev without Stripe does not enforce quotas. Production stays on the free trial."""

    explicit = env.get("QUOTA_MODE", "").strip().lower()
    if explicit:
        if explicit not in {"enforce", "unlimited"}:
            raise RuntimeError("QUOTA_MODE must be 'enforce' or 'unlimited'")
        return explicit
    if not stripe_secret and auth_mode == "dev":
        return "unlimited"
    return "enforce"


def _positive_float(env: Mapping[str, str], name: str, default: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a number") from exc
    if value <= 0:
        raise RuntimeError(f"{name} must be greater than 0")
    return value


def _positive_int(env: Mapping[str, str], name: str, default: int) -> int:
    value = int(_positive_float(env, name, float(default)))
    if value < 1:
        raise RuntimeError(f"{name} must be at least 1")
    return value


def _bounded_int(env: Mapping[str, str], name: str, default: int, *, upper: int) -> int:
    value = _positive_int(env, name, default)
    if value > upper:
        raise RuntimeError(f"{name} must be at most {upper}")
    return value


def _bounded_float(env: Mapping[str, str], name: str, default: float, *, upper: float) -> float:
    value = _positive_float(env, name, default)
    if value > upper:
        raise RuntimeError(f"{name} must be at most {upper}")
    return value


def _nonnegative_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if value < 0:
        raise RuntimeError(f"{name} must be 0 or greater")
    return value
