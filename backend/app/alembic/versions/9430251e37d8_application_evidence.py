"""Add opt-in application evidence for reviewers.

Revision ID: 9430251e37d8
Revises: d6ca84f1b923
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.alembic.utils import add_tenant_table_permissions

revision = "9430251e37d8"
down_revision = "d6ca84f1b923"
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
    op.create_table(
        "application_evidence",
        sa.Column(
            "application_id",
            sa.Uuid(),
            sa.ForeignKey("applications.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "popup_id",
            sa.Uuid(),
            sa.ForeignKey("popups.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("report", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint(
            "octet_length(report::text) <= 262144",
            name="ck_application_evidence_report_size",
        ),
    )
    op.create_index(
        "ix_application_evidence_tenant_id", "application_evidence", ["tenant_id"]
    )
    op.create_index(
        "ix_application_evidence_popup_id", "application_evidence", ["popup_id"]
    )
    add_tenant_table_permissions("application_evidence")
    # Also bind every report to its application's gathering. Avoid building
    # a second unique index on the entire applications table just for this FK.
    linked_application = """
        EXISTS (
            SELECT 1 FROM applications AS a
            WHERE a.id = application_evidence.application_id
              AND a.tenant_id = application_evidence.tenant_id
              AND a.popup_id = application_evidence.popup_id
        )
    """
    op.execute(f"""
        CREATE POLICY application_evidence_scope ON application_evidence
        AS RESTRICTIVE FOR ALL
        USING ({linked_application})
        WITH CHECK ({linked_application})
    """)
    # No viewer access, and the backoffice only reads reports.
    op.execute("REVOKE SELECT ON application_evidence FROM tenant_viewer_role")
    op.execute("REVOKE INSERT, UPDATE, DELETE ON application_evidence FROM tenant_role")


def downgrade() -> None:
    op.drop_table("application_evidence")
    op.drop_column("popups", "application_ai_evidence_enabled")
