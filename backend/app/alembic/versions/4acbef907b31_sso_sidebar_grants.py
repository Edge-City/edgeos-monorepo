"""Distinguish sidebar grants from legacy custom-home SSO grants."""

import sqlalchemy as sa
from alembic import op

revision = "4acbef907b31"
down_revision = "d5a8c3f1e7b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "third_party_grants",
        sa.Column("sidebar", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("third_party_grants", "sidebar")
