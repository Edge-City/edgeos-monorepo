"""Add tenant terms settings and human consent records."""

import sqlalchemy as sa
from alembic import op

revision = "d6ca84f1b923"
down_revision = "e4c1a9b7d2f3"
branch_labels = None
depends_on = None

choice = sa.Enum("not_asked", "yes", "no", name="updates_opt_in")


def upgrade() -> None:
    choice.create(op.get_bind())
    op.add_column("tenants", sa.Column("consent_terms_version", sa.String(64)))
    op.add_column("tenants", sa.Column("consent_terms_url", sa.String(2048)))
    op.add_column("humans", sa.Column("terms_accepted_version", sa.String(64)))
    op.add_column("humans", sa.Column("terms_accepted_at", sa.DateTime(timezone=True)))
    op.add_column(
        "humans", sa.Column("updates_opt_in", choice, server_default="not_asked")
    )
    op.add_column("humans", sa.Column("updates_opt_in_at", sa.DateTime(timezone=True)))
    op.add_column("humans", sa.Column("updates_opt_in_source", sa.String(64)))


def downgrade() -> None:
    op.drop_column("humans", "updates_opt_in_source")
    op.drop_column("humans", "updates_opt_in_at")
    op.drop_column("humans", "updates_opt_in")
    op.drop_column("humans", "terms_accepted_at")
    op.drop_column("humans", "terms_accepted_version")
    op.drop_column("tenants", "consent_terms_url")
    op.drop_column("tenants", "consent_terms_version")
    choice.drop(op.get_bind())
