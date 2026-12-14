"""SecureAI Verify contacts, requests, and approval events

Revision ID: 20261214_0011
Revises: 20261101_0010
Create Date: 2026-12-14

Workspace-scoped verified contacts with enrolled passkeys, verification
requests bound to a versioned action object, and approval events that store
the WebAuthn assertion plus the signed payload hash.

Statements match the SQLAlchemy rows in ``packages/shared``.

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0011"
down_revision: str | None = "20261101_0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "verify_contacts",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("org_id", sa.String(length=32), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("display_name", sa.String(length=120), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("phone", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("enroll_token_hash", sa.String(length=64), nullable=True),
        sa.Column("enroll_token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("credential_id", sa.String(length=512), nullable=True),
        sa.Column("public_key", sa.Text(), nullable=True),
        sa.Column("sign_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("aaguid", sa.String(length=64), nullable=True),
        sa.Column("transports", sa.String(length=255), nullable=True),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("enroll_token_hash", name="uq_verify_contacts_enroll_token_hash"),
        sa.UniqueConstraint("credential_id", name="uq_verify_contacts_credential_id"),
    )
    op.create_index("ix_verify_contacts_org_created", "verify_contacts", ["org_id", "created_at"])

    op.create_table(
        "verify_requests",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("org_id", sa.String(length=32), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "contact_id",
            sa.String(length=32),
            sa.ForeignKey("verify_contacts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("requester_user_id", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("action_version", sa.Integer(), nullable=False),
        sa.Column("action_type", sa.String(length=32), nullable=False),
        sa.Column("origin", sa.String(length=16), nullable=False),
        sa.Column("initiator_id", sa.String(length=255), nullable=False),
        sa.Column("action_parameters", sa.Text(), nullable=False),
        sa.Column("display_summary", sa.String(length=400), nullable=False),
        sa.Column("canonical_payload", sa.Text(), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("approve_token_hash", sa.String(length=64), nullable=True),
        sa.Column("approve_token_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approve_token_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("challenge_b64", sa.String(length=128), nullable=True),
        sa.Column("challenge_payload_sha256", sa.String(length=64), nullable=True),
        sa.Column("challenge_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("evidence_payload", sa.Text(), nullable=True),
        sa.Column("evidence_signature", sa.Text(), nullable=True),
        sa.Column("evidence_key_id", sa.String(length=64), nullable=True),
        sa.Column("evidence_algorithm", sa.String(length=32), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("approve_token_hash", name="uq_verify_requests_approve_token_hash"),
    )
    op.create_index("ix_verify_requests_status", "verify_requests", ["status"])
    op.execute(
        "CREATE INDEX ix_verify_requests_org_created ON verify_requests "
        "(org_id, created_at DESC, id DESC)"
    )
    op.create_index("ix_verify_requests_contact_created", "verify_requests", ["contact_id", "created_at"])

    op.create_table(
        "verify_approval_events",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column(
            "request_id",
            sa.String(length=32),
            sa.ForeignKey("verify_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("decision", sa.String(length=16), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("assertion_json", sa.Text(), nullable=True),
        sa.Column("note", sa.String(length=400), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    # One decision per request (approve or deny). Backstop for single-use races.
    op.create_index(
        "uq_verify_approval_events_request_id",
        "verify_approval_events",
        ["request_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_verify_approval_events_request_id", table_name="verify_approval_events")
    op.drop_table("verify_approval_events")
    op.drop_index("ix_verify_requests_contact_created", table_name="verify_requests")
    op.drop_index("ix_verify_requests_org_created", table_name="verify_requests")
    op.drop_index("ix_verify_requests_status", table_name="verify_requests")
    op.drop_table("verify_requests")
    op.drop_index("ix_verify_contacts_org_created", table_name="verify_contacts")
    op.drop_table("verify_contacts")
