"""SQLAlchemy models for jobs, workspaces, billing, attestations, API keys, and Verify."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    desc,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class JobRow(Base):
    """One detection job.

    History lists personal rows (``org_id`` null) or one workspace, newest
    ``created_at`` then ``id``. Those two indexes are the page seek. Alembic
    ``20261101_0009`` creates the same definitions and drops the single-column
    ``user_id`` and ``org_id`` indexes.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        Index(
            "ix_jobs_personal_created_id",
            "user_id",
            desc("created_at"),
            desc("id"),
            postgresql_where=text("org_id IS NULL"),
        ),
        Index(
            "ix_jobs_org_created_id",
            "org_id",
            desc("created_at"),
            desc("id"),
            postgresql_where=text("org_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255))
    org_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    byte_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    object_key: Mapped[str] = mapped_column(String(512))
    object_etag: Mapped[str | None] = mapped_column(String(128), nullable=True)
    status: Mapped[str] = mapped_column(String(32), index=True)
    prediction: Mapped[str | None] = mapped_column(String(16), nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class JobTombstoneRow(Base):
    """Quota placeholder left after a job row is deleted.

    History reads ``jobs`` only, so this row has no filename, score, or
    object key. ``created_at`` is the original job time, which keeps the
    row inside the same billing period. Rows that never counted (a job
    that failed before it reached the queue) do not get a placeholder.
    """

    __tablename__ = "job_tombstones"
    __table_args__ = (
        Index("ix_job_tombstones_user_created", "user_id", "created_at"),
        Index("ix_job_tombstones_org_created", "org_id", "created_at"),
    )

    job_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    org_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class BillingAccountRow(Base):
    """Personal Stripe customer. Team subscriptions live on the organization."""

    __tablename__ = "billing_accounts"
    __table_args__ = (UniqueConstraint("stripe_customer_id"),)

    user_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    plan: Mapped[str] = mapped_column(String(16), nullable=False, server_default="free")
    subscription_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Unix seconds of the last Stripe event applied to this account. Older events are ignored.
    stripe_event_created: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OrganizationRow(Base):
    __tablename__ = "organizations"
    __table_args__ = (UniqueConstraint("stripe_customer_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    plan: Mapped[str] = mapped_column(String(16), nullable=False, server_default="free")
    subscription_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    stripe_customer_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Unix seconds of the last Stripe event applied to this workspace.
    stripe_event_created: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    current_period_start: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class OrganizationMemberRow(Base):
    __tablename__ = "organization_members"

    org_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255), primary_key=True, index=True)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StripeEventRow(Base):
    __tablename__ = "stripe_events"

    id: Mapped[str] = mapped_column(String(255), primary_key=True)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class CheckoutIntentRow(Base):
    """Plan recorded when this API created a Checkout session.

    checkout.session.completed often has no line items. The webhook uses this
    row only when the event also has no price id, and only if `price_id` is
    still a configured Pro or Team price. metadata.plan is not consulted.
    Rows older than 7 days are deleted when another session is saved or a
    Stripe event is applied, including an event id that was already stored.
    """

    __tablename__ = "checkout_intents"

    session_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    plan: Mapped[str] = mapped_column(String(16), nullable=False)
    price_id: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WebhookEndpointRow(Base):
    """One HTTPS endpoint per workspace. The signing secret is stored in plaintext."""

    __tablename__ = "webhook_endpoints"

    org_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    notify_failures: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class WebhookDeliveryRow(Base):
    """One outbound POST per terminal job. Retries update this row in place."""

    __tablename__ = "webhook_deliveries"
    __table_args__ = (UniqueConstraint("job_id", name="uq_webhook_deliveries_job_id"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    org_id: Mapped[str] = mapped_column(String(32), index=True)
    job_id: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(240), nullable=True)
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    delivering_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ApiKeyRow(Base):
    """One Pro or Team API key. The secret is not stored. ``secret_hash`` is SHA-256 hex."""

    __tablename__ = "api_keys"
    __table_args__ = (UniqueConstraint("secret_hash", name="uq_api_keys_secret_hash"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(255), index=True)
    org_id: Mapped[str | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    prefix: Mapped[str] = mapped_column(String(16), nullable=False)
    secret_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class JobAttestationRow(Base):
    """One Ed25519 signature for a completed job. Re-issue updates this row."""

    __tablename__ = "job_attestations"

    job_id: Mapped[str] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    key_id: Mapped[str] = mapped_column(String(64), nullable=False)
    algorithm: Mapped[str] = mapped_column(String(32), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    signature: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class VerifyProcedureRow(Base):
    """Versioned written verification procedure for a workspace."""

    __tablename__ = "verify_procedures"
    __table_args__ = (
        Index("ix_verify_procedures_org_key_created", "org_id", "procedure_key", "created_at"),
        UniqueConstraint(
            "org_id",
            "procedure_key",
            "version",
            name="uq_verify_procedures_org_key_version",
        ),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    procedure_key: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VerifyContactRow(Base):
    """Workspace contact who can approve Verify requests with a passkey."""

    __tablename__ = "verify_contacts"
    __table_args__ = (
        Index("ix_verify_contacts_org_created", "org_id", "created_at"),
        UniqueConstraint("enroll_token_hash", name="uq_verify_contacts_enroll_token_hash"),
        UniqueConstraint("credential_id", name="uq_verify_contacts_credential_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    contact_source: Mapped[str] = mapped_column(
        String(32), nullable=False, server_default="manual_entry"
    )
    enroll_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    enroll_token_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    credential_id: Mapped[str | None] = mapped_column(String(512), nullable=True)
    public_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    sign_count: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    aaguid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    transports: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    enrolled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VerifyRequestRow(Base):
    """One Verify approval request bound to a versioned action object."""

    __tablename__ = "verify_requests"
    __table_args__ = (
        Index("ix_verify_requests_org_created", "org_id", desc("created_at"), desc("id")),
        Index("ix_verify_requests_contact_created", "contact_id", "created_at"),
        UniqueConstraint("approve_token_hash", name="uq_verify_requests_approve_token_hash"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    org_id: Mapped[str] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=False,
    )
    contact_id: Mapped[str] = mapped_column(
        ForeignKey("verify_contacts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    requester_user_id: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    action_version: Mapped[int] = mapped_column(Integer, nullable=False)
    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    origin: Mapped[str] = mapped_column(String(16), nullable=False)
    initiator_id: Mapped[str] = mapped_column(String(255), nullable=False)
    action_parameters: Mapped[str] = mapped_column(Text, nullable=False)
    display_summary: Mapped[str] = mapped_column(String(400), nullable=False)
    canonical_payload: Mapped[str] = mapped_column(Text, nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    approve_token_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approve_token_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    approve_token_used_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    procedure_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    procedure_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    procedure_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    challenge_b64: Mapped[str | None] = mapped_column(String(128), nullable=True)
    challenge_nonce_b64: Mapped[str | None] = mapped_column(String(128), nullable=True)
    challenge_payload_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    challenge_issued_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    challenge_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    plaid_ownership_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    plaid_ownership_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    callback_status: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="none"
    )
    callback_provider: Mapped[str | None] = mapped_column(String(32), nullable=True)
    callback_triggered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    callback_completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    callback_code_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    callback_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    callback_guess_failures: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default="0"
    )
    evidence_payload: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_signature: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_key_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    evidence_algorithm: Mapped[str | None] = mapped_column(String(32), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    requester_identities_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class VerifyApprovalEventRow(Base):
    """One approve or deny event, including the WebAuthn assertion when present."""

    __tablename__ = "verify_approval_events"
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_verify_approval_events_request_id"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    request_id: Mapped[str] = mapped_column(
        ForeignKey("verify_requests.id", ondelete="CASCADE"),
        nullable=False,
    )
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    assertion_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(String(400), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
