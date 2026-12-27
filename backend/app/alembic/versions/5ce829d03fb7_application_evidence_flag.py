"""Opt in to application evidence per gathering.

Revision ID: 5ce829d03fb7
Revises: 7b1e5c8d42fa
"""

import sqlalchemy as sa
from alembic import op

revision = "5ce829d03fb7"
down_revision = "7b1e5c8d42fa"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "popups",
        sa.Column(
            "application_ai_evidence_enabled",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("popups", "application_ai_evidence_enabled")
