"""Keep newsletter history per tenant and email, independently of terms."""

import sqlalchemy as sa
from alembic import op

revision = "a3d9c5e71b20"
down_revision = "c99df4ecefa1"
branch_labels = None
depends_on = None

choice = sa.Enum("not_asked", "yes", "no", name="updates_opt_in")
time = sa.DateTime(timezone=True)


def upgrade() -> None:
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
    op.execute("""
        INSERT INTO newsletter_prompts (tenant_id, email, seen_at, answer, answered_at, source)
        SELECT DISTINCT ON (tenant_id, lower(trim(updates_opt_in_email)))
            tenant_id, lower(trim(updates_opt_in_email)), coalesce(updates_opt_in_at, now()),
            updates_opt_in::text, updates_opt_in_at, updates_opt_in_source
        FROM humans
        WHERE updates_opt_in IN ('yes', 'no') AND trim(updates_opt_in_email) <> ''
        ORDER BY tenant_id, lower(trim(updates_opt_in_email)), updates_opt_in_at, id
    """)
    for table in ("newsletter_contacts", "newsletter_prompts"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY")
        op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO tenant_role")
        op.execute(f"GRANT SELECT ON {table} TO tenant_viewer_role")
        op.execute(f"""
            CREATE POLICY tenant_isolation_policy_{table} ON {table}
              USING (tenant_id = (SELECT public.app_effective_tenant_id()))
              WITH CHECK (tenant_id = (SELECT public.app_effective_tenant_id()))
        """)
    for name in (
        "updates_opt_in",
        "updates_opt_in_at",
        "updates_opt_in_source",
        "updates_opt_in_email",
    ):
        op.drop_column("humans", name)
    choice.drop(op.get_bind())


def downgrade() -> None:
    choice.create(op.get_bind())
    op.add_column(
        "humans", sa.Column("updates_opt_in", choice, server_default="not_asked")
    )
    op.add_column("humans", sa.Column("updates_opt_in_at", time))
    op.add_column("humans", sa.Column("updates_opt_in_source", sa.String(64)))
    op.add_column("humans", sa.Column("updates_opt_in_email", sa.String(255)))
    op.execute("""
        UPDATE humans h SET updates_opt_in = p.answer::updates_opt_in,
            updates_opt_in_at = p.answered_at, updates_opt_in_source = p.source,
            updates_opt_in_email = p.email
        FROM newsletter_prompts p
        WHERE p.tenant_id = h.tenant_id AND p.email = lower(trim(h.email))
          AND p.answer IS NOT NULL AND length(p.email) <= 255
    """)
    op.drop_table("newsletter_prompts")
    op.drop_table("newsletter_contacts")
    for name in (
        "newsletter_opt_outs_updated_at",
        "newsletter_list_updated_at",
        "newsletter_url",
        "consent_privacy_url",
    ):
        op.drop_column("tenants", name)
