"""Distinguish sidebar grants from legacy custom-home SSO grants."""

import sqlalchemy as sa
from alembic import op

revision = "4acbef907b31"
down_revision = "6e67ada5fa7e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "third_party_grants",
        sa.Column("sidebar", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("third_party_grants", "sidebar")
