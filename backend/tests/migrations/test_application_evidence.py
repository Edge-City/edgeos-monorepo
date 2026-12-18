from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlmodel import Session

from app.api.application.models import Applications
from app.api.application_evidence.models import ApplicationEvidence
from app.api.human.models import Humans
from app.api.sales_flow.models import SalesFlows


@pytest.fixture
def stored_report(test_engine, tenant_a):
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
        yield connection, app


def _as_tenant(connection, tenant_id):
    connection.exec_driver_sql("SET LOCAL ROLE tenant_role")
    connection.execute(
        text("SELECT set_config('app.tenant_id', :tenant, true)"),
        {"tenant": str(tenant_id)},
    )


def _visible(connection, app):
    return connection.execute(
        text(
            "SELECT application_id FROM application_evidence WHERE application_id = :id"
        ),
        {"id": app.id},
    ).scalar_one_or_none()


def test_evidence_grants_and_tenant_isolation(stored_report):
    connection, app = stored_report
    assert connection.exec_driver_sql("""
        SELECT has_table_privilege('tenant_role', 'application_evidence', 'SELECT'),
               has_table_privilege('tenant_role', 'application_evidence', 'INSERT, UPDATE, DELETE'),
               has_table_privilege('tenant_viewer_role', 'application_evidence', 'SELECT')
    """).one() == (True, False, False)
    _as_tenant(connection, app.tenant_id)
    assert _visible(connection, app) == app.id
    _as_tenant(connection, uuid4())
    assert _visible(connection, app) is None


def test_misfiled_reports_are_invisible_even_to_named_tenant(
    stored_report, popup_tenant_a, popup_tenant_b
):
    connection, app = stored_report
    for other in (popup_tenant_a, popup_tenant_b):
        # The owner can bypass RLS. Neither a wrong popup nor a wrong tenant
        # may expose the resulting report to that tenant's own role.
        connection.execute(
            text(
                "UPDATE application_evidence SET tenant_id = :tenant, popup_id = :popup "
                "WHERE application_id = :id"
            ),
            {"tenant": other.tenant_id, "popup": other.id, "id": app.id},
        )
        _as_tenant(connection, other.tenant_id)
        assert _visible(connection, app) is None
        connection.exec_driver_sql("RESET ROLE")


def test_tenant_policy_checks_scope_on_writes(
    stored_report, popup_tenant_a, popup_tenant_b
):
    connection, app = stored_report
    # Grant writes only inside this rolled-back transaction to exercise WITH CHECK.
    connection.exec_driver_sql(
        "GRANT INSERT, UPDATE ON application_evidence TO tenant_role"
    )
    _as_tenant(connection, app.tenant_id)
    assert (
        connection.execute(
            text(
                "UPDATE application_evidence SET report = '{}' WHERE application_id = :id"
            ),
            {"id": app.id},
        ).rowcount
        == 1
    )
    with (
        pytest.raises(ProgrammingError, match="row-level security"),
        connection.begin_nested(),
    ):
        connection.execute(
            text(
                "UPDATE application_evidence SET popup_id = :popup WHERE application_id = :id"
            ),
            {"popup": popup_tenant_a.id, "id": app.id},
        )
    connection.exec_driver_sql("RESET ROLE")
    connection.execute(
        text("DELETE FROM application_evidence WHERE application_id = :id"),
        {"id": app.id},
    )
    _as_tenant(connection, popup_tenant_b.tenant_id)
    with (
        pytest.raises(ProgrammingError, match="row-level security"),
        connection.begin_nested(),
    ):
        connection.execute(
            text(
                "INSERT INTO application_evidence (application_id, tenant_id, popup_id, report) "
                "VALUES (:id, :tenant, :popup, '{}')"
            ),
            {
                "id": app.id,
                "tenant": popup_tenant_b.tenant_id,
                "popup": popup_tenant_b.id,
            },
        )


def test_report_size_is_bounded_in_bytes(stored_report):
    connection, app = stored_report
    with pytest.raises(IntegrityError, match="ck_application_evidence_report_size"):
        connection.execute(
            text(
                "UPDATE application_evidence SET report = jsonb_build_object('x', repeat('é', 131072)) "
                "WHERE application_id = :id"
            ),
            {"id": app.id},
        )
