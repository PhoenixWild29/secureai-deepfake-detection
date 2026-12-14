"""SecureAI Verify compliance receipt, contact source, callback fallback

Revision ID: 20261214_0012
Revises: 20261214_0011
Create Date: 2026-12-14

Adds workspace verification procedures, contact enrollment source metadata,
request-level procedure snapshots and callback-fallback columns, and
challenge_issued_at for compliance evidence timestamps.

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0012"
down_revision: str | None = "20261214_0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "verify_procedures",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column(
            "org_id",
            sa.String(length=32),
            sa.ForeignKey("organizations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("procedure_key", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("created_by", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "org_id",
            "procedure_key",
            "version",
            name="uq_verify_procedures_org_key_version",
        ),
    )
    op.create_index(
        "ix_verify_procedures_org_key_created",
        "verify_procedures",
        ["org_id", "procedure_key", "created_at"],
    )

    op.add_column(
        "verify_contacts",
        sa.Column(
            "contact_source",
            sa.String(length=32),
            nullable=False,
            server_default="manual_entry",
        ),
    )

    op.add_column(
        "verify_requests",
        sa.Column("procedure_key", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column("procedure_version", sa.Integer(), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column("procedure_id", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column("challenge_issued_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column(
            "callback_status",
            sa.String(length=16),
            nullable=False,
            server_default="none",
        ),
    )
    op.add_column(
        "verify_requests",
        sa.Column("callback_provider", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column("callback_triggered_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column("callback_completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column("callback_code_hash", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column(
            "callback_attempts",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.create_index(
        "ix_verify_requests_callback_status",
        "verify_requests",
        ["callback_status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_verify_requests_callback_status", table_name="verify_requests")
    op.drop_column("verify_requests", "callback_attempts")
    op.drop_column("verify_requests", "callback_code_hash")
    op.drop_column("verify_requests", "callback_completed_at")
    op.drop_column("verify_requests", "callback_triggered_at")
    op.drop_column("verify_requests", "callback_provider")
    op.drop_column("verify_requests", "callback_status")
    op.drop_column("verify_requests", "challenge_issued_at")
    op.drop_column("verify_requests", "procedure_id")
    op.drop_column("verify_requests", "procedure_version")
    op.drop_column("verify_requests", "procedure_key")
    op.drop_column("verify_contacts", "contact_source")
    op.drop_index("ix_verify_procedures_org_key_created", table_name="verify_procedures")
    op.drop_table("verify_procedures")
