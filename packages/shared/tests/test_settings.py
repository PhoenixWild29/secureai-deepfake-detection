import pytest

from secureai_shared.settings import load_settings


def test_api_clerk_mode_requires_issuer() -> None:
    with pytest.raises(RuntimeError, match="CLERK_ISSUER"):
        load_settings({"DATABASE_URL": "postgresql+psycopg://db", "REDIS_URL": "redis://localhost:6379/0"}, role="api")


def test_worker_clerk_mode_does_not_require_issuer() -> None:
    settings = load_settings(
        {"DATABASE_URL": "postgresql+psycopg://db", "REDIS_URL": "redis://localhost:6379/0"},
        role="worker",
    )
    assert settings.auth_mode == "clerk"
    assert settings.queue_backend == "redis"
    assert settings.cors_origins == ("http://localhost:3000",)


def test_cors_wildcard_is_rejected() -> None:
    with pytest.raises(RuntimeError, match="CORS_ORIGINS"):
        load_settings(
            {
                "AUTH_MODE": "dev",
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "CORS_ORIGINS": "*",
            },
            role="api",
        )


def test_dev_mode_still_requires_database_and_redis() -> None:
    settings = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
        },
        role="api",
    )
    assert settings.auth_mode == "dev"
    assert settings.dev_subject == "user_dev"


def test_s3_bucket_auto_create_stays_off() -> None:
    settings = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "STORAGE_BACKEND": "s3",
            "S3_BUCKET": "secureai",
            "S3_ACCESS_KEY_ID": "key",
            "S3_SECRET_ACCESS_KEY": "secret",
        },
        role="api",
    )
    assert settings.s3_auto_create_bucket is False
    enabled = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "STORAGE_BACKEND": "s3",
            "S3_BUCKET": "secureai",
            "S3_ACCESS_KEY_ID": "key",
            "S3_SECRET_ACCESS_KEY": "secret",
            "S3_AUTO_CREATE_BUCKET": "true",
        },
        role="worker",
    )
    assert enabled.s3_auto_create_bucket is True


def test_webhook_attempts_are_capped() -> None:
    with pytest.raises(RuntimeError, match="WEBHOOK_MAX_ATTEMPTS"):
        load_settings(
            {
                "AUTH_MODE": "dev",
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "WEBHOOK_MAX_ATTEMPTS": "11",
            },
            role="worker",
        )


def test_stuck_lease_must_outlast_the_detector() -> None:
    with pytest.raises(RuntimeError, match="STUCK_JOB_SECONDS"):
        load_settings(
            {
                "AUTH_MODE": "dev",
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "DETECTOR_TIMEOUT_SECONDS": "60",
                "STUCK_JOB_SECONDS": "60",
            },
            role="worker",
        )


def test_dev_without_stripe_does_not_enforce_quotas() -> None:
    settings = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
        },
        role="api",
    )
    assert settings.quota_mode == "unlimited"
    assert settings.stripe_secret_key == ""
    assert settings.quota_free == 10
    assert settings.quota_pro == 500
    assert settings.quota_team == 2000


def test_clerk_without_stripe_keeps_the_free_trial() -> None:
    settings = load_settings(
        {
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "CLERK_ISSUER": "https://example.clerk.accounts.dev",
        },
        role="api",
    )
    assert settings.auth_mode == "clerk"
    assert settings.quota_mode == "enforce"


def test_explicit_quota_mode_overrides_the_dev_default() -> None:
    settings = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "QUOTA_MODE": "enforce",
        },
        role="api",
    )
    assert settings.quota_mode == "enforce"
    with pytest.raises(RuntimeError, match="QUOTA_MODE"):
        load_settings(
            {
                "AUTH_MODE": "dev",
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "QUOTA_MODE": "off",
            },
            role="api",
        )


def test_sentry_and_admin_allowlist_default_off() -> None:
    settings = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
        },
        role="api",
    )
    assert settings.sentry_dsn == ""
    assert settings.sentry_environment == ""
    assert settings.admin_user_ids == ()


def test_sentry_and_admin_allowlist_are_read() -> None:
    settings = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "SENTRY_DSN": " https://public@o0.ingest.sentry.io/1 ",
            "SENTRY_ENVIRONMENT": "staging",
            "ADMIN_USER_IDS": "user_a, user_b",
        },
        role="worker",
    )
    assert settings.sentry_dsn == "https://public@o0.ingest.sentry.io/1"
    assert settings.sentry_environment == "staging"
    assert settings.admin_user_ids == ("user_a", "user_b")


def test_api_key_create_limit_defaults_and_rejects_negative() -> None:
    settings = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
        },
        role="api",
    )
    assert settings.rate_limit_api_keys == 10
    disabled = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "RATE_LIMIT_API_KEYS": "0",
        },
        role="api",
    )
    assert disabled.rate_limit_api_keys == 0
    with pytest.raises(RuntimeError, match="RATE_LIMIT_API_KEYS"):
        load_settings(
            {
                "AUTH_MODE": "dev",
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "RATE_LIMIT_API_KEYS": "-1",
            },
            role="api",
        )


def test_redis_backend_requires_url() -> None:
    with pytest.raises(RuntimeError, match="REDIS_URL"):
        load_settings({"AUTH_MODE": "dev", "DATABASE_URL": "postgresql+psycopg://db"}, role="worker")


def test_console_delivery_is_dev_only() -> None:
    with pytest.raises(RuntimeError, match="VERIFY_DELIVERY_PROVIDER=console"):
        load_settings(
            {
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "CLERK_ISSUER": "https://example.clerk.accounts.dev",
                "VERIFY_DELIVERY_PROVIDER": "console",
            },
            role="api",
        )


def test_clerk_defaults_verify_delivery_away_from_console() -> None:
    settings = load_settings(
        {
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "CLERK_ISSUER": "https://example.clerk.accounts.dev",
        },
        role="api",
    )
    assert settings.verify_delivery_provider == "email"


def test_verify_smtp_settings_load() -> None:
    settings = load_settings(
        {
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "CLERK_ISSUER": "https://example.clerk.accounts.dev",
            "VERIFY_DELIVERY_PROVIDER": "email",
            "VERIFY_EMAIL_FROM": "verify@example.com",
            "VERIFY_SMTP_HOST": "smtp.example.com",
            "VERIFY_SMTP_PORT": "465",
            "VERIFY_SMTP_USERNAME": "smtp-user",
            "VERIFY_SMTP_PASSWORD": "smtp-pass",
            "VERIFY_SMTP_USE_TLS": "false",
            "VERIFY_SMTP_USE_SSL": "true",
        },
        role="api",
    )
    assert settings.verify_email_from == "verify@example.com"
    assert settings.verify_email_transport == "auto"
    assert settings.verify_smtp_host == "smtp.example.com"
    assert settings.verify_smtp_port == 465
    assert settings.verify_smtp_username == "smtp-user"
    assert settings.verify_smtp_password == "smtp-pass"
    assert settings.verify_smtp_use_tls is False
    assert settings.verify_smtp_use_ssl is True


def test_verify_gmail_api_settings_load() -> None:
    settings = load_settings(
        {
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "CLERK_ISSUER": "https://example.clerk.accounts.dev",
            "VERIFY_DELIVERY_PROVIDER": "email",
            "VERIFY_EMAIL_TRANSPORT": "gmail_api",
            "VERIFY_EMAIL_FROM": "hello@secureai.dev",
            "VERIFY_GMAIL_CLIENT_ID": "cid.apps.googleusercontent.com",
            "VERIFY_GMAIL_CLIENT_SECRET": "gsecret",
            "VERIFY_GMAIL_REFRESH_TOKEN": "rtoken",
        },
        role="api",
    )
    assert settings.verify_email_transport == "gmail_api"
    assert settings.verify_email_from == "hello@secureai.dev"
    assert settings.verify_gmail_client_id == "cid.apps.googleusercontent.com"
    assert settings.verify_gmail_client_secret == "gsecret"
    assert settings.verify_gmail_refresh_token == "rtoken"
    assert settings.verify_gmail_token_uri == "https://oauth2.googleapis.com/token"
    assert settings.verify_gmail_api_base == "https://gmail.googleapis.com"


def test_verify_email_transport_rejects_unknown() -> None:
    with pytest.raises(RuntimeError, match="VERIFY_EMAIL_TRANSPORT"):
        load_settings(
            {
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "CLERK_ISSUER": "https://example.clerk.accounts.dev",
                "VERIFY_EMAIL_TRANSPORT": "ses",
            },
            role="api",
        )


def test_dev_defaults_verify_delivery_to_console() -> None:
    settings = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
        },
        role="api",
    )
    assert settings.verify_delivery_provider == "console"
    assert settings.verify_callback_provider == "console"
    assert settings.verify_callback_fallback_seconds == 900
    assert settings.trusted_proxy_ips == ()


def test_console_callback_is_dev_only() -> None:
    with pytest.raises(RuntimeError, match="VERIFY_CALLBACK_PROVIDER=console"):
        load_settings(
            {
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "CLERK_ISSUER": "https://example.clerk.accounts.dev",
                "VERIFY_CALLBACK_PROVIDER": "console",
            },
            role="api",
        )


def test_trusted_proxy_ips_parse() -> None:
    settings = load_settings(
        {
            "AUTH_MODE": "dev",
            "DATABASE_URL": "postgresql+psycopg://db",
            "REDIS_URL": "redis://localhost:6379/0",
            "TRUSTED_PROXY_IPS": "10.0.0.0/8,127.0.0.1",
            "VERIFY_CALLBACK_FALLBACK_SECONDS": "600",
        },
        role="api",
    )
    assert settings.trusted_proxy_ips == ("10.0.0.0/8", "127.0.0.1")
    assert settings.verify_callback_fallback_seconds == 600


def test_plaid_env_allows_sandbox_development_production() -> None:
    for value in ("sandbox", "development", "production"):
        settings = load_settings(
            {
                "AUTH_MODE": "dev",
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "PLAID_ENV": value,
            },
            role="api",
        )
        assert settings.plaid_env == value
    with pytest.raises(RuntimeError, match="PLAID_ENV"):
        load_settings(
            {
                "AUTH_MODE": "dev",
                "DATABASE_URL": "postgresql+psycopg://db",
                "REDIS_URL": "redis://localhost:6379/0",
                "PLAID_ENV": "live",
            },
            role="api",
        )
