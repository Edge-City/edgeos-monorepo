from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlmodel import col, delete

from app.api.application.models import Applications
from app.api.application.schemas import ApplicationStatus
from app.api.human.models import Humans
from app.api.popup.models import Popups
from app.api.popup_reviewer.models import PopupReviewers
from app.api.sales_flow.models import SalesFlows
from app.api.sales_flow.schemas import SalesFlowReviewersMode
from app.core.security import create_access_token


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _url(application, popup_id=None):
    return f"/api/v1/applications/{application.id}/evidence-context?popup_id={popup_id or application.popup_id}"


@pytest.fixture
def application(db, tenant_a):
    popup = Popups(tenant_id=tenant_a.id, name="Evidence", slug=f"evidence-{uuid4()}")
    human = Humans(
        tenant_id=tenant_a.id, email=f"{uuid4()}@example.com", first_name="Demo"
    )
    scope = {"tenant_id": tenant_a.id, "popup_id": popup.id}
    flow = SalesFlows(**scope, name="Apply", slug="apply")
    app = Applications(
        **scope,
        human_id=human.id,
        sales_flow_id=flow.id,
        status=ApplicationStatus.IN_REVIEW.value,
        submitted_at=datetime.now(UTC),
        custom_fields={
            "\ue000": None,
            "\U00010000": False,
            "goal": "Sew",
            "days": [1, "七"],
        },
    )
    db.add_all([popup, human, flow, app])
    db.commit()
    try:
        yield app
    finally:
        db.rollback()
        db.exec(delete(PopupReviewers).where(col(PopupReviewers.popup_id) == popup.id))
        db.exec(delete(Applications).where(col(Applications.id) == app.id))
        db.exec(delete(SalesFlows).where(col(SalesFlows.id) == flow.id))
        db.exec(delete(Popups).where(col(Popups.id) == popup.id))
        db.exec(delete(Humans).where(col(Humans.id) == human.id))
        db.commit()


@pytest.fixture
def enabled(db, application):
    popup = db.get(Popups, application.popup_id)
    popup.application_ai_evidence_enabled = True
    db.commit()
    return application


def test_database_default_is_off(test_engine, tenant_a):
    with test_engine.connect() as connection:
        enabled = connection.execute(
            text(
                "INSERT INTO popups (id, tenant_id, name, slug, status) "
                "VALUES (:id, :tenant, 'Evidence', :slug, 'draft') "
                "RETURNING application_ai_evidence_enabled"
            ),
            {"id": uuid4(), "tenant": tenant_a.id, "slug": f"evidence-{uuid4()}"},
        ).scalar_one()
        assert enabled is False


def test_popup_opt_in_enforced_on_every_read(client, admin_token_tenant_a, application):
    headers = _headers(admin_token_tenant_a)
    popup_url = f"/api/v1/popups/{application.popup_id}"
    flag = "application_ai_evidence_enabled"
    assert client.get(popup_url, headers=headers).json()[flag] is False
    assert client.get(_url(application), headers=headers).status_code == 404
    for value, expected in [(True, 200), (False, 404)]:
        result = client.patch(popup_url, headers=headers, json={flag: value})
        assert result.json()[flag] is value
        assert client.get(_url(application), headers=headers).status_code == expected


def test_only_revision_inputs_match_the_list(client, enabled, operator_token_tenant_a):
    headers = _headers(operator_token_tenant_a)
    params = {"popup_id": enabled.popup_id, "status_filter": "in review"}
    page = client.get("/api/v1/applications", params=params, headers=headers).json()
    [listed] = page["results"]
    result = client.get(_url(enabled), headers=headers)
    assert result.status_code == 200
    assert result.headers["cache-control"] == "private, no-store"
    assert result.json() == {
        "id": listed["id"],
        "popup_id": listed["popup_id"],
        "tenant_id": listed["tenant_id"],
        "human_id": listed["human_id"],
        "submitted_at": listed["submitted_at"],
        "updated_at": listed["updated_at"],
        "human": {"first_name": listed["human"]["first_name"], "last_name": None},
        "custom_fields": [
            [key, listed["custom_fields"][key]]
            for key in ["days", "goal", "\U00010000", "\ue000"]
        ],
    }
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert client.request(method, _url(enabled), headers=headers).status_code == 405


@pytest.mark.parametrize(
    "status", [s for s in ApplicationStatus if s != ApplicationStatus.IN_REVIEW]
)
def test_only_in_review(client, db, enabled, admin_token_tenant_a, status):
    enabled.status = status.value
    db.commit()
    result = client.get(_url(enabled), headers=_headers(admin_token_tenant_a))
    assert result.status_code == 404


def test_denials_are_indistinguishable(
    client,
    enabled,
    viewer_token_tenant_a,
    check_in_controller_token_tenant_a,
    admin_api_key_factory,
    admin_token_tenant_a,
    admin_token_tenant_b,
    superadmin_token,
):
    _, key = admin_api_key_factory(scopes=["applications:read"])
    portal = create_access_token(subject=enabled.human_id, token_type="human")
    wrong_popup = client.get(
        _url(enabled, uuid4()), headers=_headers(admin_token_tenant_a)
    )
    assert wrong_popup.status_code == 404
    for token in (
        viewer_token_tenant_a,
        check_in_controller_token_tenant_a,
        admin_token_tenant_b,
        superadmin_token,  # No selected tenant
        portal,
        key,
        None,
    ):
        response = client.get(_url(enabled), headers=_headers(token) if token else {})
        assert response.status_code == 404
        assert response.json() == wrong_popup.json()
        assert "no-store" in response.headers["cache-control"]


def test_superadmin_must_select_matching_tenant(
    client, enabled, superadmin_token, tenant_b
):
    for tenant, expected in [(tenant_b.id, 404), (enabled.tenant_id, 200)]:
        headers = {**_headers(superadmin_token), "X-Tenant-Id": str(tenant)}
        assert client.get(_url(enabled), headers=headers).status_code == expected


def test_override_requires_exact_flow_reviewer(
    client,
    db,
    enabled,
    operator_user_tenant_a,
    operator_token_tenant_a,
    admin_token_tenant_a,
    superadmin_token,
):
    flow = db.get(SalesFlows, enabled.sales_flow_id)
    flow.reviewers_mode = SalesFlowReviewersMode.override
    assignment = PopupReviewers(
        tenant_id=enabled.tenant_id,
        popup_id=enabled.popup_id,
        user_id=operator_user_tenant_a.id,
    )
    db.add(assignment)
    db.commit()
    url = _url(enabled)
    headers = _headers(operator_token_tenant_a)
    assert client.get(url, headers=headers).status_code == 404
    assignment.sales_flow_id = flow.id
    db.commit()
    assert client.get(url, headers=headers).status_code == 200
    assert client.get(url, headers=_headers(admin_token_tenant_a)).status_code == 404
    admin = {**_headers(superadmin_token), "X-Tenant-Id": str(enabled.tenant_id)}
    assert client.get(url, headers=admin).status_code == 404
    db.delete(assignment)
    db.commit()
    assert client.get(url, headers=headers).status_code == 404
