"""Store versioned terms acceptance and tenant newsletter history."""

import sqlalchemy as sa
from alembic import op

from app.alembic.utils import (
    add_tenant_table_permissions,
    remove_tenant_table_permissions,
)

revision = "e7c4b2a91f63"
down_revision = "d5a8c3f1e7b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    time = sa.DateTime(timezone=True)
    op.add_column("humans", sa.Column("terms_accepted_version", sa.String(64)))
    op.add_column("humans", sa.Column("terms_accepted_at", time))
    op.add_column("tenants", sa.Column("consent_terms_version", sa.String(64)))
    op.add_column("tenants", sa.Column("consent_terms_url", sa.String(2048)))
    op.add_column("tenants", sa.Column("consent_privacy_url", sa.String(2048)))
    op.add_column("tenants", sa.Column("newsletter_url", sa.String(2048)))
    op.add_column("tenants", sa.Column("newsletter_list_updated_at", time))
    op.add_column("tenants", sa.Column("newsletter_opt_outs_updated_at", time))
    op.create_table(
        "newsletter_contacts",
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("email", sa.String(), primary_key=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("updated_at", time, nullable=False),
        sa.CheckConstraint("status IN ('subscribed', 'opted_out')"),
    )
    op.create_table(
        "newsletter_prompts",
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("email", sa.String(), primary_key=True),
        sa.Column("seen_at", time, nullable=False),
        sa.Column("answer", sa.String()),
        sa.Column("answered_at", time),
        sa.Column("source", sa.String(64)),
        sa.Column("subscribed_at", time),
        sa.CheckConstraint("answer IN ('yes', 'no')"),
    )
    add_tenant_table_permissions("newsletter_contacts")
    add_tenant_table_permissions("newsletter_prompts")


def downgrade() -> None:
    for table in ("newsletter_prompts", "newsletter_contacts"):
        remove_tenant_table_permissions(table)
        op.drop_table(table)
    for name in (
        "newsletter_opt_outs_updated_at",
        "newsletter_list_updated_at",
        "newsletter_url",
        "consent_privacy_url",
        "consent_terms_url",
        "consent_terms_version",
    ):
        op.drop_column("tenants", name)
    op.drop_column("humans", "terms_accepted_at")
    op.drop_column("humans", "terms_accepted_version")
