"""Bind updates choices to the email address that made them."""

import sqlalchemy as sa
from alembic import op

revision = "f7b3e08c51a4"
down_revision = "9430251e37d8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Existing choices have no verified address and must not be inferred.
    op.add_column("humans", sa.Column("updates_opt_in_email", sa.String(255)))


def downgrade() -> None:
    # Older exports cannot distinguish an opt-in for a different address.
    op.execute(
        """
        UPDATE humans
        SET updates_opt_in = 'not_asked',
            updates_opt_in_at = NULL,
            updates_opt_in_source = NULL
        WHERE (updates_opt_in_email IS NULL AND updates_opt_in = 'yes')
           OR (updates_opt_in_email IS NOT NULL
               AND updates_opt_in_email IS DISTINCT FROM lower(trim(email)))
        """
    )
    op.drop_column("humans", "updates_opt_in_email")
