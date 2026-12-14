"""Verify slice 3: challenge nonce + Plaid ownership columns

Revision ID: 20261214_0014
Revises: 20261214_0013
Create Date: 2026-12-14

Stores the WebAuthn challenge nonce for auditor recomputation and optional
Plaid bank-ownership check results on bank-change requests.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0014"
down_revision: str | None = "20261214_0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "verify_requests",
        sa.Column("challenge_nonce_b64", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column("plaid_ownership_status", sa.String(length=32), nullable=True),
    )
    op.add_column(
        "verify_requests",
        sa.Column("plaid_ownership_detail", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("verify_requests", "plaid_ownership_detail")
    op.drop_column("verify_requests", "plaid_ownership_status")
    op.drop_column("verify_requests", "challenge_nonce_b64")
