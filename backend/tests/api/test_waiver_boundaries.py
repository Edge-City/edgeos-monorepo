"""Waiver policies on the generic popup and check-in routes."""

from decimal import Decimal
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest
from sqlmodel import select

from app.api.attendee.models import AttendeeProducts, Attendees
from app.api.human.models import Humans
from app.api.popup.models import Popups
from app.api.popup.router import _audit_waiver_collection
from app.api.product.models import Products
from app.api.waiver import crud as waiver_crud
from app.api.waiver.models import WaiverAuditEvent


@pytest.fixture
def popup(db, tenant_a):
    popup = Popups(
        name="Waiver boundary fixture",
        slug=f"waiver-boundary-{uuid4().hex}",
        tenant_id=tenant_a.id,
    )
    db.add(popup)
    db.commit()
    db.refresh(popup)
    return popup


def _headers(token, tenant):
    return {"Authorization": f"Bearer {token}", "X-Tenant-Id": str(tenant.id)}


def _events(db, popup_id):
    return db.exec(
        select(WaiverAuditEvent).where(WaiverAuditEvent.popup_id == popup_id)
    ).all()


@pytest.mark.parametrize(
    ("token_fixture", "actor_fixture"),
    [
        ("superadmin_token", "superadmin_user"),
        ("admin_token_tenant_a", "admin_user_tenant_a"),
    ],
)
def test_admin_waiver_collection_transitions_are_audited(
    client,
    db,
    tenant_a,
    popup,
    request,
    token_fixture,
    actor_fixture,
):
    token = request.getfixturevalue(token_fixture)
    headers = _headers(token, tenant_a)
    creation = client.post(
        "/api/v1/popups",
        headers=headers,
        json={
            "name": f"Waivers {uuid4().hex}",
            "sale_type": "direct",
            "waivers_enabled": True,
        },
    )
    path = f"/api/v1/popups/{popup.id}"
    enabling = client.patch(path, headers=headers, json={"waivers_enabled": True})

    actor_id = request.getfixturevalue(actor_fixture).id
    assert creation.status_code == 201, creation.text
    assert creation.json()["waivers_enabled"] is True
    created_id = UUID(creation.json()["id"])
    (created_event,) = _events(db, created_id)
    assert created_event.event == "waivers_enabled"
    assert created_event.actor_user_id == actor_id
    assert created_event.entity_type == "popup"
    assert created_event.entity_id == created_id
    assert created_event.tenant_id == tenant_a.id

    assert enabling.status_code == 200, enabling.text
    assert enabling.json()["waivers_enabled"] is True
    repeated = client.patch(path, headers=headers, json={"waivers_enabled": True})
    assert repeated.status_code == 200, repeated.text
    assert len(_events(db, popup.id)) == 1

    disabling = client.patch(path, headers=headers, json={"waivers_enabled": False})
    assert disabling.status_code == 200, disabling.text
    assert disabling.json()["waivers_enabled"] is False
    events = _events(db, popup.id)
    assert sorted(event.event for event in events) == [
        "waivers_disabled",
        "waivers_enabled",
    ]
    assert all(event.actor_user_id == actor_id for event in events)


def test_admin_api_key_cannot_change_waiver_collection(
    client, db, tenant_a, popup, admin_api_key_factory
):
    _, token = admin_api_key_factory(scopes=["events:read"])
    headers = _headers(token, tenant_a)
    name = f"Waivers {uuid4().hex}"
    creation = client.post(
        "/api/v1/popups",
        headers=headers,
        json={"name": name, "sale_type": "direct", "waivers_enabled": True},
    )
    enabling = client.patch(
        f"/api/v1/popups/{popup.id}", headers=headers, json={"waivers_enabled": True}
    )

    assert creation.status_code == 403, creation.text
    assert enabling.status_code == 403, enabling.text
    assert db.exec(select(Popups).where(Popups.name == name)).first() is None
    db.refresh(popup)
    assert popup.waivers_enabled is False
    assert _events(db, popup.id) == []


def test_operator_can_save_without_changing_waiver_flag(
    client, db, tenant_a, popup, operator_token_tenant_a
):
    headers = _headers(operator_token_tenant_a, tenant_a)
    creation = client.post(
        "/api/v1/popups",
        headers=headers,
        json={
            "name": f"Waivers Off {uuid4().hex}",
            "sale_type": "direct",
            "waivers_enabled": False,
        },
    )
    assert creation.status_code == 201, creation.text
    response = client.patch(
        f"/api/v1/popups/{popup.id}",
        headers=headers,
        json={"tagline": "Updated", "waivers_enabled": False},
    )
    assert response.status_code == 200, response.text
    assert response.json()["tagline"] == "Updated"

    db.refresh(popup)
    popup.waivers_enabled = True
    db.add(popup)
    db.commit()
    disabling = client.patch(
        f"/api/v1/popups/{popup.id}", headers=headers, json={"waivers_enabled": False}
    )
    assert disabling.status_code == 403, disabling.text
    db.refresh(popup)
    assert popup.waivers_enabled is True
    assert _events(db, popup.id) == []


def test_waiver_audit_failure_rolls_back_create_and_update(
    client, db, tenant_a, popup, admin_token_tenant_a
):
    headers = _headers(admin_token_tenant_a, tenant_a)
    name = f"Waiver Transaction {uuid4().hex}"
    nonexistent_actor = uuid4()

    def write_invalid_audit(session, popup_row, *, actor_id):
        assert actor_id != nonexistent_actor
        _audit_waiver_collection(session, popup_row, actor_id=nonexistent_actor)

    with patch("app.api.popup.router._audit_waiver_collection", write_invalid_audit):
        creation = client.post(
            "/api/v1/popups",
            headers=headers,
            json={"name": name, "sale_type": "direct", "waivers_enabled": True},
        )
        update = client.patch(
            f"/api/v1/popups/{popup.id}",
            headers=headers,
            json={"waivers_enabled": True},
        )
    assert creation.status_code == 404, creation.text
    assert update.status_code == 404, update.text
    assert db.exec(select(Popups).where(Popups.name == name)).first() is None
    db.refresh(popup)
    assert popup.waivers_enabled is False
    assert _events(db, popup.id) == []


def test_admin_api_key_cannot_scan_or_read_waiver_advice(
    client,
    db,
    tenant_a,
    popup,
    admin_api_key_factory,
    check_in_controller_token_tenant_a,
):
    popup.waivers_enabled = True
    human = Humans(
        tenant_id=tenant_a.id, email=f"waiver-boundary-{uuid4().hex}@example.com"
    )
    product = Products(
        tenant_id=tenant_a.id,
        popup_id=popup.id,
        name="Waiver boundary ticket",
        slug=f"waiver-boundary-{uuid4().hex}",
        price=Decimal("0"),
        category="ticket",
        requires_check_in=True,
    )
    db.add_all([popup, human, product])
    db.flush()
    attendee = Attendees(
        tenant_id=tenant_a.id,
        popup_id=popup.id,
        human_id=human.id,
        name="Synthetic Attendee",
        category="main",
        email=human.email,
    )
    db.add(attendee)
    db.flush()
    ticket = AttendeeProducts(
        tenant_id=tenant_a.id,
        attendee_id=attendee.id,
        product_id=product.id,
        check_in_code=uuid4().hex[:8].upper(),
        product_category_snapshot=product.category,
        requires_check_in_snapshot=True,
    )
    db.add(ticket)
    db.commit()

    _, raw_key = admin_api_key_factory(scopes=["events:read"])
    path = f"/api/v1/attendees/check-in/{ticket.check_in_code}"
    with patch.object(
        waiver_crud, "scan_status", wraps=waiver_crud.scan_status
    ) as scan_status:
        key_response = client.post(
            path,
            params={"popup_id": str(popup.id)},
            headers=_headers(raw_key, tenant_a),
            json={"source": "qr"},
        )
        assert key_response.status_code == 403, key_response.text
        assert "waiver_status" not in key_response.json()
        assert "waiver_required" not in key_response.json()
        scan_status.assert_not_called()

        staff_response = client.post(
            path,
            params={"popup_id": str(popup.id)},
            headers=_headers(check_in_controller_token_tenant_a, tenant_a),
            json={"source": "qr"},
        )
        assert staff_response.status_code == 200, staff_response.text
        assert staff_response.json()["total_scans"] == 1
        # The flag alone must not tell staff to collect an unpublished waiver.
        assert staff_response.json()["waiver_status"] is None
        assert staff_response.json()["waiver_required"] is None
        scan_status.assert_called_once()
