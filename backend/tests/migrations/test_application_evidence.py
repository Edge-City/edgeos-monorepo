from uuid import uuid4

from sqlalchemy import text
from sqlmodel import Session

from app.api.application.models import Applications
from app.api.application_evidence.models import ApplicationEvidence
from app.api.human.models import Humans
from app.api.sales_flow.models import SalesFlows


def test_evidence_default_grants_and_tenant_isolation(test_engine, tenant_a):
    # As in test_schema_contracts, use the migrated schema and roll back only our rows.
    popup_id = uuid4()
    with test_engine.connect() as connection, Session(connection) as db:
        enabled = connection.execute(
            text(
                "INSERT INTO popups (id, tenant_id, name, slug, status) "
                "VALUES (:id, :tenant, 'Evidence', :slug, 'draft') "
                "RETURNING application_ai_evidence_enabled"
            ),
            {"id": popup_id, "tenant": tenant_a.id, "slug": f"evidence-{popup_id}"},
        ).scalar_one()
        assert enabled is False
        flow = SalesFlows(
            tenant_id=tenant_a.id, popup_id=popup_id, name="Apply", slug="apply"
        )
        db.add(flow)
        db.flush()
        human = Humans(tenant_id=flow.tenant_id, email=f"{uuid4()}@example.com")
        app = Applications(
            tenant_id=flow.tenant_id,
            popup_id=flow.popup_id,
            human_id=human.id,
            sales_flow_id=flow.id,
        )
        db.add_all([human, app])
        db.flush()
        db.add(
            ApplicationEvidence(
                application_id=app.id,
                tenant_id=flow.tenant_id,
                popup_id=flow.popup_id,
                report={},
            )
        )
        db.flush()
        assert connection.exec_driver_sql("""
            SELECT has_table_privilege('tenant_role', 'application_evidence', 'SELECT'),
                   has_table_privilege('tenant_role', 'application_evidence', 'INSERT, UPDATE, DELETE'),
                   has_table_privilege('tenant_viewer_role', 'application_evidence', 'SELECT')
        """).one() == (True, False, False)
        connection.exec_driver_sql("SET LOCAL ROLE tenant_role")
        for tenant_id, visible in [(flow.tenant_id, 1), (uuid4(), 0)]:
            connection.execute(
                text("SELECT set_config('app.tenant_id', :tenant, true)"),
                {"tenant": str(tenant_id)},
            )
            assert (
                connection.execute(
                    text(
                        "SELECT count(*) FROM application_evidence WHERE application_id = :id"
                    ),
                    {"id": app.id},
                ).scalar_one()
                == visible
            )
