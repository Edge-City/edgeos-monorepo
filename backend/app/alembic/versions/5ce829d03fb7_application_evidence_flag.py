"""Opt in to application evidence per gathering.

Revision ID: 5ce829d03fb7
Revises: d5a8c3f1e7b4
"""

import sqlalchemy as sa
from alembic import op

revision = "5ce829d03fb7"
down_revision = "d5a8c3f1e7b4"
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
