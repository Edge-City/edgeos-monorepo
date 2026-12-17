"""Bind updates choices to the email address that made them."""

import sqlalchemy as sa
from alembic import op

revision = "f7b3e08c51a4"
down_revision = "d6ca84f1b923"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing choices have no verified address and must not be inferred.
    op.add_column("humans", sa.Column("updates_opt_in_email", sa.String(255)))


def downgrade() -> None:
    op.drop_column("humans", "updates_opt_in_email")
