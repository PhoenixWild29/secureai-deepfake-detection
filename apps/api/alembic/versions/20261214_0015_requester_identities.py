"""Verify: snapshot requester identities on each request

Revision ID: 20261214_0015
Revises: 20261214_0014
Create Date: 2026-12-14

Stores the creator's normalized verified emails/phones (and optional
credential ids) resolved at create time so self-approval stays fail-closed
even if Clerk or VERIFY_MEMBER_IDENTITIES later changes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0015"
down_revision: str | None = "20261214_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "verify_requests",
        sa.Column("requester_identities_json", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("verify_requests", "requester_identities_json")
