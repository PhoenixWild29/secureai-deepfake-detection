"""Verify callback wrong-guess counter

Revision ID: 20261214_0013
Revises: 20261214_0012
Create Date: 2026-12-14

Adds ``callback_guess_failures`` so wrong OTP attempts can lock the code after
five failures without reusing ``callback_attempts`` (which counts triggers).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261214_0013"
down_revision: str | None = "20261214_0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "verify_requests",
        sa.Column(
            "callback_guess_failures",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )


def downgrade() -> None:
    op.drop_column("verify_requests", "callback_guess_failures")
