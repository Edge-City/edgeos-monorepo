import hmac
import json
from base64 import b64decode, b64encode
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from io import BytesIO
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pikepdf
import pytest
from loguru import logger
from PIL import Image, ImageDraw
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, func, select

from app.api.application.models import Applications
from app.api.attendee.models import AttendeeProducts, Attendees
from app.api.attendee_category.models import AttendeeCategories
from app.api.check_in.models import CheckIn
from app.api.email_template.models import EmailTemplates
from app.api.human.models import Humans
from app.api.payment.models import PaymentProducts, Payments
from app.api.popup.models import Popups
from app.api.product.models import Products
from app.api.shared.enums import UserRole
from app.api.user.models import Users
from app.api.waiver import coverage
from app.api.waiver.documents import create_pdf
from app.api.waiver.mail import send_waiver_email
from app.api.waiver.models import (
    WaiverAuditEvent,
    WaiverLegacyRecord,
    WaiverSignature,
    WaiverSignatureParticipant,
    WaiverTemplateVersion,
)
from app.core.config import settings
from app.core.security import create_access_token
from app.services.email.service import EmailService
from tests._flow_helpers import provision_default_flow

BASE = "/api/v1/waivers"
HMAC_SECRET = "synthetic-waiver-evidence-key-never-used-in-production"
ADULT_DOB = "1990-06-15"
CHILD_DOB = "2021-06-15"


class PrivateBucket:
    def __init__(self):
        self.objects: dict[str, bytes] = {}
        self.uploads = 0
        self.reject_uploads = False

    def upload_bytes(self, key: str, content: bytes, content_type: str) -> None:
        self.uploads += 1
        assert content_type == "application/pdf"
        if self.reject_uploads:
            raise OSError("Private bucket temporarily unavailable")
        self.objects[key] = content

    def download_bytes(self, key: str, *, max_bytes: int) -> bytes:
        content = self.objects[key]
        assert 0 < len(content) <= max_bytes
        return content


@pytest.fixture
def waiver_io(monkeypatch):
    bucket = PrivateBucket()
    mail = AsyncMock(return_value=True)
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "test-key")
    monkeypatch.setattr(
        settings, "WAIVER_HMAC_KEYS", {"test-key": SecretStr(HMAC_SECRET)}
    )
    monkeypatch.setattr("app.api.waiver.router.get_waiver_storage", lambda: bucket)
    monkeypatch.setattr("app.api.waiver.router.send_waiver_email", mail)
    return bucket, mail


@pytest.fixture
def waiver_security_events():
    events = []
    sink = logger.add(
        lambda message: events.append(
            {
                key: message.record["extra"][key]
                for key in ("waiver_event", "waiver_entity_id")
            }
        ),
        filter=lambda record: "waiver_event" in record["extra"],
    )
    try:
        yield events
    finally:
        logger.remove(sink)


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _human_auth(human):
    return _auth(create_access_token(subject=human.id, token_type="human"))


def _popup(db, tenant, *, enabled=True):
    popup = Popups(
        tenant_id=tenant.id,
        slug=f"waivers-{uuid4().hex}",
        name="Synthetic waiver gathering",
        waivers_enabled=enabled,
    )
    db.add(popup)
    db.commit()
    return popup


def _human(db, tenant):
    human = Humans(
        tenant_id=tenant.id,
        email=f"waiver-{uuid4().hex}@example.com",
        first_name="Jamie",
        last_name="Example",
    )
    db.add(human)
    db.flush()
    return human


def _attendee(db, popup, name="Jamie Example", **fields):
    attendee = Attendees(
        tenant_id=popup.tenant_id, popup_id=popup.id, name=name, **fields
    )
    db.add(attendee)
    db.flush()
    return attendee


def _product(db, popup, *, category="ticket", active=True):
    product = Products(
        tenant_id=popup.tenant_id,
        popup_id=popup.id,
        slug=f"admission-{uuid4().hex}",
        name="Synthetic product",
        price=Decimal("25"),
        category=category,
        is_active=active,
        requires_check_in=True,
    )
    db.add(product)
    db.flush()
    return product


def _ticket(db, product, attendee=None, *, revoked=False, payment_line=None):
    ticket = AttendeeProducts(
        tenant_id=product.tenant_id,
        attendee_id=attendee.id if attendee else None,
        product_id=product.id,
        check_in_code=uuid4().hex[:8].upper(),
        product_category_snapshot=product.category,
        requires_check_in_snapshot=product.requires_check_in,
        revoked_at=datetime.now(UTC) if revoked else None,
        payment_id=payment_line.payment_id if payment_line else None,
        payment_product_id=payment_line.id if payment_line else None,
        unit_index=0 if payment_line else None,
    )
    db.add(ticket)
    db.flush()
    return ticket


def _payment_line(db, product, buyer, *, attendee=None):
    payment = Payments(
        tenant_id=product.tenant_id,
        popup_id=product.popup_id,
        buyer_human_id=buyer.id,
        status="approved",
        amount=product.price,
        currency="USD",
    )
    db.add(payment)
    db.flush()
    line = PaymentProducts(
        tenant_id=product.tenant_id,
        payment_id=payment.id,
        product_id=product.id,
        attendee_id=attendee.id if attendee else None,
        quantity=1,
        product_name=product.name,
        product_price=product.price,
        product_category=product.category,
        requires_check_in_snapshot=product.requires_check_in,
        product_currency="USD",
    )
    db.add(line)
    db.flush()
    return line


def _draft(**content):
    return {
        "content": {
            "title": "Sample waiver",
            "intro": "Read the activity rules.",
            "clauses": [
                {"id": "gear", "heading": "Equipment", "body": "Wear a helmet."},
                {"id": "route", "heading": "Route", "body": "Stay on the trail."},
            ],
            "closing": "Sign below.",
            "esign_notice": "I agree to sign electronically.",
            "guardian_notice": "I am the child's guardian.",
            "photo_prompt": "May we take photos?",
            "pending_counsel_review": True,
            "required_acknowledgments": [
                {"id": "activities", "text": "I understand the rules."}
            ],
            **content,
        }
    }


def _publish(client, popup, admin, *, requires_resign=False):
    response = _publish_response(client, popup, admin, requires_resign=requires_resign)
    assert response.status_code == 200, response.text
    return response.json()


def _publish_response(
    client, popup, admin, *, requires_resign=False, draft_sha256=None
):
    draft_url = f"{BASE}/{popup.id}/template"
    if draft_sha256 is None:
        draft = client.get(draft_url, headers=admin)
        assert draft.status_code == 200, draft.text
        draft_sha256 = draft.json()["draft_sha256"]
    return client.post(
        f"{draft_url}/publish",
        headers=admin,
        json={
            "requires_resign": requires_resign,
            "expected_draft_sha256": draft_sha256,
        },
    )


def _create_and_publish(client, popup, admin):
    response = client.post(f"{BASE}/{popup.id}/template", headers=admin, json=_draft())
    assert response.is_success, response.text
    return _publish(client, popup, admin)


def _kiosk_session(client, popup, headers):
    response = client.post(
        f"{BASE}/{popup.id}/kiosk/session", headers=headers, json={"pin": "123456"}
    )
    assert response.status_code == 201, response.text
    return _auth(response.json()["token"])


def _kiosk_handoff(client, popup, headers, attendee, version):
    response = client.post(
        f"{BASE}/{popup.id}/kiosk/handoff",
        headers=headers,
        json={
            "attendee_id": str(attendee.id),
            "version_id": version["id"],
            "content_sha256": version["content_sha256"],
        },
    )
    assert response.status_code == 201, response.text
    return _auth(response.json()["grant"])


def _participant(attendee, dob=ADULT_DOB):
    return {
        "attendee_id": str(attendee.id),
        "legal_name": attendee.name,
        "date_of_birth": dob,
    }


def _signing_body(version, *participants, signer_name="Jamie Example"):
    return {
        "version_id": version["id"],
        "content_sha256": version["content_sha256"],
        "signer_legal_name": signer_name,
        "esign_consent": True,
        "signature": {"kind": "typed", "data": signer_name},
        "acknowledgments": {"activities": True},
        "participants": list(participants),
    }


def _my_waiver(client, popup, headers):
    response = client.get(f"{BASE}/my/{popup.slug}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _sign(client, popup, headers, body):
    return client.post(f"{BASE}/my/{popup.slug}/sign", headers=headers, json=body)


@contextmanager
def _tenant_crud(db, tenant_id):
    with db.get_bind().begin() as connection:
        connection.exec_driver_sql("SET LOCAL ROLE tenant_role")
        connection.execute(
            text("SELECT set_config('app.tenant_id', :tenant, true)"),
            {"tenant": str(tenant_id)},
        )
        with Session(bind=connection) as scoped:
            yield scoped
            scoped.flush()


def _roster(client, popup, headers, **filters):
    response = client.post(
        f"{BASE}/{popup.id}/roster/search", headers=headers, json=filters
    )
    assert response.status_code == 200, response.text
    return response.json()


def _signatures(db, popup):
    return db.exec(
        select(WaiverSignature)
        .where(WaiverSignature.popup_id == popup.id)
        .execution_options(populate_existing=True)
    ).all()


@pytest.fixture
def signer(db, tenant_a):
    popup = _popup(db, tenant_a)
    human = _human(db, tenant_a)
    attendee = _attendee(db, popup, human_id=human.id, email=human.email)
    ticket = _ticket(db, _product(db, popup), attendee)
    db.commit()
    return popup, human, attendee, ticket


def test_publish_hash_no_op_and_stale_signing(
    client, db, signer, admin_token_tenant_a, waiver_io
):
    popup, human, attendee, _ = signer
    admin = _auth(admin_token_tenant_a)
    portal = _human_auth(human)
    template_url = f"{BASE}/{popup.id}/template"
    assert _my_waiver(client, popup, portal)["version"] is None

    first = _create_and_publish(client, popup, admin)
    assert first["version_number"] == 1
    assert first["requires_resign"] is False
    snapshot = first["content"]
    canonical = json.dumps(
        snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    assert first["content_sha256"] == sha256(canonical).hexdigest()
    assert snapshot["settings"]["majority_age"] == 18
    unchanged = _publish(client, popup, admin)
    assert unchanged == first
    unchanged_resign = _publish_response(client, popup, admin, requires_resign=True)
    assert unchanged_resign.status_code == 409
    assert unchanged_resign.json()["detail"]["code"] == "resign_unchanged"

    edited = _draft()
    edited["content"]["clauses"].reverse()
    response = client.put(template_url, headers=admin, json=edited)
    assert response.is_success, response.text
    stale_draft = _publish_response(
        client, popup, admin, draft_sha256=first["content_sha256"]
    )
    assert stale_draft.status_code == 409
    assert stale_draft.json()["detail"]["code"] == "draft_changed"
    assert _my_waiver(client, popup, portal)["version"]["id"] == first["id"]
    second = _publish(client, popup, admin, requires_resign=True)
    assert second["version_number"] == 2
    assert second["id"] != first["id"]
    assert second["content_sha256"] != first["content_sha256"]
    assert second["requires_resign"] is True
    assert second["content"]["clauses"] == edited["content"]["clauses"]
    since_first_publish = db.get(WaiverTemplateVersion, UUID(first["id"]))
    assert since_first_publish.content == snapshot

    # Both an old version and the current ID paired with the old hash must fail.
    stale = _signing_body(first, _participant(attendee))
    for submitted in (stale, stale | {"version_id": second["id"]}):
        reply = _sign(client, popup, portal, submitted)
        assert reply.status_code == 409
        assert reply.json()["detail"]["code"] == "version_changed"

    current = _signing_body(second, _participant(attendee))
    for invalid in ({"esign_consent": False}, {"acknowledgments": {}}):
        assert _sign(client, popup, portal, current | invalid).status_code == 422
    underage_self = _signing_body(second, _participant(attendee, CHILD_DOB))
    assert _sign(client, popup, portal, underage_self).status_code == 403
    assert _signatures(db, popup) == []
    bucket, mail = waiver_io
    assert bucket.objects == {}
    mail.assert_not_called()


@pytest.mark.usefixtures("waiver_io")
def test_staff_and_tenant_boundaries(
    client,
    db,
    signer,
    tenant_b,
    admin_token_tenant_a,
    admin_token_tenant_b,
    operator_token_tenant_a,
    viewer_token_tenant_a,
    check_in_controller_token_tenant_a,
):
    popup, human, attendee, _ = signer
    foreign_human = _human(db, tenant_b)
    db.commit()
    admin = _auth(admin_token_tenant_a)
    other_admin = _auth(admin_token_tenant_b)
    portal = _human_auth(human)
    template_url = f"{BASE}/{popup.id}/template"
    roster_url = f"{BASE}/{popup.id}/roster/search"
    assert client.post(template_url, json=_draft()).status_code == 401
    for headers in (
        _auth(operator_token_tenant_a),
        _auth(viewer_token_tenant_a),
        _auth(check_in_controller_token_tenant_a),
    ):
        assert (
            client.post(template_url, headers=headers, json=_draft()).status_code == 403
        )
        assert (
            client.put(template_url, headers=headers, json=_draft()).status_code == 403
        )
        assert (
            client.post(
                f"{template_url}/publish",
                headers=headers,
                json={"requires_resign": False},
            ).status_code
            == 403
        )

    _create_and_publish(client, popup, admin)
    assert (
        client.put(template_url, headers=other_admin, json=_draft()).status_code == 404
    )
    assert client.post(roster_url, headers=other_admin, json={}).status_code == 404
    assert client.post(roster_url, headers=portal, json={}).status_code == 403
    portal_url = f"{BASE}/my/{popup.slug}"
    assert client.get(portal_url, headers=_human_auth(foreign_human)).status_code == 404
    assert client.get(portal_url, headers=admin).status_code == 403
    assert (
        client.post(
            f"{BASE}/{popup.id}/door",
            headers=portal,
            json={"attendee_id": str(attendee.id)},
        ).status_code
        == 401
    )


@pytest.mark.usefixtures("waiver_io")
def test_portal_signing_authority_and_guardian_dob(
    client, db, signer, tenant_a, tenant_b, admin_token_tenant_a
):
    popup, human, self_attendee, self_ticket = signer
    flow = provision_default_flow(db, popup)
    other_human = _human(db, tenant_a)
    own_application = Applications(
        tenant_id=tenant_a.id,
        popup_id=popup.id,
        sales_flow_id=flow.id,
        human_id=human.id,
        status="accepted",
    )
    db.add(own_application)
    kid_category = AttendeeCategories(
        tenant_id=tenant_a.id,
        popup_id=popup.id,
        sales_flow_id=flow.id,
        key="kid",
        display_meta={"label": "Child"},
    )
    db.add(kid_category)
    db.flush()
    minor_fields = {"additional_data": {"date_of_birth": CHILD_DOB}}
    managed_child = _attendee(
        db,
        popup,
        "Managed Child",
        managed_by_human_id=human.id,
        category_id=kid_category.id,
        **minor_fields,
    )
    application_child = _attendee(
        db,
        popup,
        "Application Child",
        application_id=own_application.id,
        category_id=kid_category.id,
        **minor_fields,
    )
    alleged_child = _attendee(
        db,
        popup,
        "Child Without Stored DOB",
        application_id=own_application.id,
        category_id=kid_category.id,
        managed_by_human_id=human.id,
    )
    linked_child = _attendee(
        db,
        popup,
        "Linked Child",
        human_id=other_human.id,
        application_id=own_application.id,
        category_id=kid_category.id,
        **minor_fields,
    )
    other_managed_child = _attendee(
        db,
        popup,
        "Child Managed by Someone Else",
        human_id=other_human.id,
        application_id=own_application.id,
        managed_by_human_id=other_human.id,
        category_id=kid_category.id,
        **minor_fields,
    )
    unrelated_child = _attendee(db, popup, "Unrelated Child", **minor_fields)
    companion = _attendee(
        db,
        popup,
        "Adult Companion",
        human_id=other_human.id,
        application_id=own_application.id,
        managed_by_human_id=human.id,
        additional_data={"date_of_birth": ADULT_DOB},
    )
    same_email = _attendee(db, popup, "Same Email", email=human.email)
    other_popup = _popup(db, tenant_a)
    foreign_popup = _popup(db, tenant_b)
    wrong_popup = _attendee(db, other_popup, human_id=human.id)
    foreign_attendee = _attendee(db, foreign_popup)
    product = db.get(Products, self_ticket.product_id)
    for attendee in (
        managed_child,
        application_child,
        alleged_child,
        same_email,
    ):
        _ticket(db, product, attendee)
    _ticket(db, product, linked_child)
    _ticket(db, product, other_managed_child)
    # Ticket purchases alone do not expose the recipient in either portal list.
    _ticket(
        db,
        product,
        unrelated_child,
        payment_line=_payment_line(db, product, human, attendee=unrelated_child),
    )
    # The adult companion is on the current human's application and order.
    _ticket(
        db,
        product,
        companion,
        payment_line=_payment_line(db, product, human, attendee=companion),
    )
    _ticket(db, _product(db, other_popup), wrong_popup)
    _ticket(db, _product(db, foreign_popup), foreign_attendee)
    db.commit()

    admin = _auth(admin_token_tenant_a)
    version = _create_and_publish(client, popup, admin)
    headers = _human_auth(human)
    portal_status = _my_waiver(client, popup, headers)
    visible = {item["attendee_id"]: item["role"] for item in portal_status["attendees"]}
    assert visible == {
        str(self_attendee.id): "self",
        str(managed_child.id): "minor",
        str(application_child.id): "minor",
    }
    assert portal_status["in_person_attendees"] == [
        {"name": alleged_child.name, "reason": "unknown_basis"},
        {"name": linked_child.name, "reason": "linked_minor"},
    ]
    # The new list only projects names already available from the attendee
    # portal, not purchase recipients or children managed by someone else.
    accessible = client.get(f"/api/v1/attendees/my/popup/{popup.id}", headers=headers)
    assert accessible.status_code == 200, accessible.text
    assert {item["name"] for item in portal_status["in_person_attendees"]} <= {
        item["name"] for item in accessible.json()["results"]
    }
    assert {
        item["attendee_id"]: item["dob_known"] for item in portal_status["attendees"]
    } == {
        str(self_attendee.id): False,
        str(managed_child.id): True,
        str(application_child.id): True,
    }
    assert "date_of_birth" not in json.dumps(portal_status)
    assert CHILD_DOB not in json.dumps(portal_status)

    guardian = {
        "guardian_name": "Jamie Example",
        "guardian_phone": "+12025550124",
        "guardian_attestation": True,
    }
    for attendee, dob, expected_error in (
        (companion, ADULT_DOB, 403),
        (companion, CHILD_DOB, 403),
        (same_email, ADULT_DOB, 403),
        (alleged_child, CHILD_DOB, 403),
        (linked_child, CHILD_DOB, 403),
        (other_managed_child, CHILD_DOB, 403),
        (unrelated_child, CHILD_DOB, 403),
        (wrong_popup, ADULT_DOB, 404),
        (foreign_attendee, ADULT_DOB, 404),
    ):
        # One unauthorized participant must reject the whole submission.
        body = _signing_body(
            version, _participant(self_attendee), _participant(attendee, dob)
        )
        response = _sign(client, popup, headers, body | guardian)
        assert response.status_code == expected_error, response.text
    forged_birth_date = (
        _signing_body(version, _participant(managed_child, "2020-06-15")) | guardian
    )
    assert _sign(client, popup, headers, forged_birth_date).status_code == 422
    missing_guardian = _signing_body(version, _participant(managed_child, CHILD_DOB))
    assert _sign(client, popup, headers, missing_guardian).status_code == 422
    assert (
        _sign(
            client,
            popup,
            headers,
            missing_guardian | guardian | {"guardian_attestation": False},
        ).status_code
        == 422
    )
    assert _signatures(db, popup) == []

    omitted_child_dob = _participant(managed_child, CHILD_DOB)
    del omitted_child_dob["date_of_birth"]

    response = _sign(
        client,
        popup,
        headers,
        _signing_body(
            version,
            _participant(self_attendee),
            omitted_child_dob,
            _participant(application_child, CHILD_DOB),
        )
        | guardian,
    )
    assert response.is_success, response.text
    assert response.json()["pdf_ready"] is True
    signature_id = UUID(response.json()["id"])
    assert db.get(WaiverSignature, signature_id).guardian_attestation is True
    rows = db.exec(
        select(WaiverSignatureParticipant).where(
            WaiverSignatureParticipant.signature_id == signature_id
        )
    ).all()
    assert {str(row.attendee_id): row.role for row in rows} == visible
    assert {str(row.attendee_id): row.date_of_birth.isoformat() for row in rows} == {
        str(self_attendee.id): ADULT_DOB,
        str(managed_child.id): CHILD_DOB,
        str(application_child.id): CHILD_DOB,
    }
    assert {
        item["status"] for item in _my_waiver(client, popup, headers)["attendees"]
    } == {"signed"}

    companion_response = _sign(
        client,
        popup,
        _human_auth(other_human),
        _signing_body(version, _participant(companion), signer_name=companion.name),
    )
    assert companion_response.is_success, companion_response.text


@pytest.mark.usefixtures("waiver_io")
def test_portal_lists_only_required_attendees_as_pending_in_person(
    client, db, signer, tenant_a, admin_token_tenant_a
):
    popup, human, parent, parent_ticket = signer
    child_account = _human(db, tenant_a)
    child = _attendee(
        db,
        popup,
        "Managed Child",
        human_id=child_account.id,
        managed_by_human_id=human.id,
        additional_data={"date_of_birth": CHILD_DOB},
    )
    product = db.get(Products, parent_ticket.product_id)
    db.commit()

    version = _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    headers = _human_auth(human)
    response = _sign(
        client, popup, headers, _signing_body(version, _participant(parent))
    )
    assert response.is_success, response.text

    status = _my_waiver(client, popup, headers)
    assert [
        (row["attendee_id"], row["status"], row["required"])
        for row in status["attendees"]
    ] == [
        (str(parent.id), "signed", True),
    ]
    assert status["in_person_attendees"] == []

    _ticket(db, product, child)
    db.commit()
    assert _my_waiver(client, popup, headers)["in_person_attendees"] == [
        {"name": child.name, "reason": "linked_minor"},
    ]


@pytest.mark.usefixtures("waiver_io")
def test_online_check_in_waivers_follow_selectable_required_ticket_holders(
    client, db, signer, tenant_a, admin_token_tenant_a
):
    popup, buyer, parent, parent_ticket = signer
    popup.self_check_in_enabled = True
    db.add(popup)
    adult = _attendee(
        db,
        popup,
        "Linked Adult",
        human_id=_human(db, tenant_a).id,
        additional_data={"date_of_birth": ADULT_DOB},
    )
    admission = db.get(Products, parent_ticket.product_id)
    adult_ticket = _ticket(
        db,
        admission,
        adult,
        payment_line=_payment_line(db, admission, buyer, attendee=adult),
    )
    add_on_holder = _attendee(db, popup, "Add-on Holder")
    add_on = _product(db, popup, category="merch")
    add_on_ticket = _ticket(
        db,
        add_on,
        add_on_holder,
        payment_line=_payment_line(db, add_on, buyer, attendee=add_on_holder),
    )
    db.commit()

    version = _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    headers = _human_auth(buyer)
    response = _sign(
        client, popup, headers, _signing_body(version, _participant(parent))
    )
    assert response.is_success, response.text
    status = _my_waiver(client, popup, headers)
    assert [row["attendee_id"] for row in status["attendees"]] == [str(parent.id)]
    assert status["in_person_attendees"] == []

    check_in = f"/api/v1/check-ins/my/{popup.slug}"
    response = client.get(f"{check_in}/options", headers=headers)
    assert response.is_success, response.text
    options = response.json()
    assert {row["attendee_product_id"] for row in options["tickets"]} == {
        str(parent_ticket.id),
        str(adult_ticket.id),
        str(add_on_ticket.id),
    }
    assert options["waiver_statuses"] == ["missing", "signed"]

    scoped = _auth(
        create_access_token(
            subject=buyer.id,
            token_type="human",
            issued_via="third_party",
            scopes=["events:read"],
        )
    )
    assert client.get(f"{BASE}/my/{popup.slug}", headers=scoped).status_code == 403
    restricted = client.get(f"{check_in}/options", headers=scoped)
    assert restricted.is_success, restricted.text
    assert restricted.json()["tickets"] == options["tickets"]
    assert restricted.json()["waiver_statuses"] is None

    response = client.post(
        check_in, headers=headers, json={"attendee_product_id": str(adult_ticket.id)}
    )
    assert response.is_success, response.text
    response = client.get(f"{check_in}/options", headers=headers)
    assert response.is_success, response.text
    assert response.json()["waiver_statuses"] == ["signed"]


def test_portal_self_dob_omission_only_with_snapshot(
    client, db, signer, tenant_a, admin_token_tenant_a, waiver_io
):
    popup, human, unknown, _ = signer
    known_human = _human(db, tenant_a)
    known = _attendee(
        db,
        popup,
        "Known Adult",
        human_id=known_human.id,
        additional_data={"date_of_birth": ADULT_DOB},
    )
    db.commit()
    version = _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    # Unknown self DOBs still need manual entry. The profile is not a source of
    # authority when that field wasn't frozen at creation.
    absent = {"attendee_id": str(unknown.id), "legal_name": unknown.name}
    response = _sign(client, popup, _human_auth(human), _signing_body(version, absent))
    assert response.status_code == 422, response.text

    portal = _human_auth(known_human)
    (status,) = _my_waiver(client, popup, portal)["attendees"]
    assert status["dob_known"] is True
    omitted = {"attendee_id": str(known.id), "legal_name": known.name}
    response = _sign(client, popup, portal, _signing_body(version, omitted))
    assert response.status_code == 201, response.text
    matching = _sign(client, popup, portal, _signing_body(version, _participant(known)))
    assert matching.status_code == 201, matching.text
    assert matching.json()["id"] == response.json()["id"]
    wrong = _sign(
        client,
        popup,
        portal,
        _signing_body(version, _participant(known, "1991-06-15")),
    )
    assert wrong.status_code == 422, wrong.text
    (stored,) = _signatures(db, popup)
    (participant,) = db.exec(
        select(WaiverSignatureParticipant).where(
            WaiverSignatureParticipant.signature_id == stored.id
        )
    ).all()
    assert participant.date_of_birth.isoformat() == ADULT_DOB
    bucket, mail = waiver_io
    assert bucket.uploads == 1
    mail.assert_awaited_once()


@pytest.mark.usefixtures("waiver_io")
def test_roster_tracks_admission_status_and_resign_cutoff(
    client, db, signer, admin_token_tenant_a
):
    popup, human, attendee, ticket = signer
    active_product = db.get(Products, ticket.product_id)
    revoked_only = _attendee(db, popup, "Revoked Only")
    inactive_only = _attendee(db, popup, "Inactive Only")
    merch_only = _attendee(db, popup, "Merch Only")
    no_ticket = _attendee(db, popup, "No Ticket")
    _ticket(db, active_product, attendee)
    _ticket(db, active_product, revoked_only, revoked=True)
    _ticket(db, _product(db, popup, active=False), inactive_only)
    _ticket(db, _product(db, popup, category="merch"), merch_only)
    _ticket(db, active_product, payment_line=_payment_line(db, active_product, human))
    db.commit()

    admin = _auth(admin_token_tenant_a)
    portal = _human_auth(human)
    first = _create_and_publish(client, popup, admin)
    assert _roster(client, popup, admin)["total"] == 5
    required = _roster(client, popup, admin, required=True, status="missing", limit=1)
    assert required["total"] == 1
    assert [row["attendee_id"] for row in required["results"]] == [str(attendee.id)]
    assert required["results"][0]["last_reminded_at"] is None
    skipped = _roster(client, popup, admin, required=True, limit=1, offset=1)
    assert skipped["total"] == 1
    assert skipped["results"] == []
    not_required = _roster(client, popup, admin, required=False)
    assert {row["attendee_id"] for row in not_required["results"]} == {
        str(row.id) for row in (revoked_only, inactive_only, merch_only, no_ticket)
    }

    response = _sign(
        client, popup, portal, _signing_body(first, _participant(attendee))
    )
    assert response.is_success, response.text
    assert _roster(client, popup, admin, status="signed")["total"] == 1
    template_url = f"{BASE}/{popup.id}/template"
    for version_number, requires_resign, expected_status, outdated_reason in (
        (2, False, "signed", None),
        (3, True, "outdated", "requires_resign"),
        (4, False, "outdated", "requires_resign"),
    ):
        response = client.put(
            template_url,
            headers=admin,
            json=_draft(intro=f"Rules for version {version_number}."),
        )
        assert response.is_success, response.text
        current = _publish(client, popup, admin, requires_resign=requires_resign)
        roster = _roster(client, popup, admin, required=True, status=expected_status)
        assert roster["total"] == 1
        assert roster["results"][0]["attendee_id"] == str(attendee.id)
        (status,) = _my_waiver(client, popup, portal)["attendees"]
        assert status["status"] == expected_status
        assert status["outdated_reason"] == outdated_reason

    response = _sign(
        client, popup, portal, _signing_body(current, _participant(attendee))
    )
    assert response.is_success, response.text
    assert _roster(client, popup, admin, required=True, status="outdated")["total"] == 0
    assert _roster(client, popup, admin, required=True, status="signed")["total"] == 1


def test_pdf_preserves_multilingual_marks_and_escapes_unsupported_glyphs():
    now = datetime.now(UTC)
    name = "Łódź Đặng Αθήνα Москва 中文 한국어"
    version = WaiverTemplateVersion(
        published_at=now,
        content={
            "title": "Sample",
            "photo_prompt": "かな \U0001f989",
            "settings": {"photo_consent_enabled": True},
        },
    )
    signature = WaiverSignature(
        created_at=now,
        esign_consent_at=now,
        signature_kind="typed",
        signature_data=name,
    )
    participant = WaiverSignatureParticipant(
        attendee_id=uuid4(), legal_name=name, role="self", photo_consent=True
    )
    with pikepdf.open(BytesIO(create_pdf(version, signature, [participant]))) as pdf:
        page = pdf.pages[0]
        fonts = list(page.Resources.Font.values())
        embedded = [
            font for font in fonts
            if font.Subtype == "/TrueType" and "/FontFile2" in font.FontDescriptor
        ]
        for face in ("DejaVuSans", "DejaVuSans-Bold"):
            font = next(f for f in embedded if str(f.BaseFont).endswith("+" + face))
            cmap = font.ToUnicode.read_bytes()
            for char in "ŁĐặΑМ":
                assert f"<{ord(char):04X}>".encode() in cmap
        marks = [
            bytes(operands[0])
            for operands, op in pikepdf.parse_content_stream(page)
            if str(op) == "Tj"
        ]
        assert any(b"[U+1F989]" in mark for mark in marks)
        assert "かな".encode("utf-16-be") in marks
        for word in ("中文", "한국어"):
            assert marks.count(word.encode("utf-16-be")) >= 3


@pytest.mark.parametrize("prompt", [None, "Photo terms. " * 900], ids=["absent", "long"])
def test_pdf_photo_answers_stay_with_prompt(prompt):
    now = datetime.now(UTC)
    version = WaiverTemplateVersion(
        published_at=now,
        content={
            "title": "Family waiver",
            "photo_prompt": prompt,
            "settings": {"photo_consent_enabled": prompt is not None},
        },
    )
    signature = WaiverSignature(
        created_at=now,
        esign_consent_at=now,
        signature_kind="typed",
        signature_data="Morgan Example",
        guardian_name="Morgan Example",
    )
    participants = [
        WaiverSignatureParticipant(
            attendee_id=uuid4(),
            legal_name=name,
            role=role,
            photo_consent=choice if prompt else None,
        )
        for name, role, choice in [
            ("Morgan Example", "self", True),
            ("Riley Example", "minor", False),
            ("Alex Example", "minor", None),
        ]
    ]
    with pikepdf.open(BytesIO(create_pdf(version, signature, participants))) as pdf:
        pages = [
            " ".join(
                str(operands[0])
                for operands, operator in pikepdf.parse_content_stream(page)
                if str(operator) == "Tj"
            )
            for page in pdf.pages
        ]
    if prompt:
        start = next(i for i, page in enumerate(pages) if "Photo consent" in page)
        end = max(i for i, page in enumerate(pages) if "Photo terms." in page)
        assert end > start
        section = pages[end]
        assert section.rindex("Photo terms.") < section.index("answer:")
        assert "Morgan Example's answer: Yes" in section
        assert "Riley Example's answer: No" in section
        assert "Alex Example's answer: Not recorded" in section
        assert "Photo terms." in pages[start]
    else:
        assert "answer:" not in " ".join(pages)


def test_pdf_retry_integrity_and_scope(
    client, db, signer, tenant_a, tenant_b, admin_token_tenant_a, waiver_io
):
    bucket, mail = waiver_io
    popup, human, attendee, _ = signer
    unrelated = _human(db, tenant_a)
    foreign = _human(db, tenant_b)
    db.commit()
    admin = _auth(admin_token_tenant_a)
    portal = _human_auth(human)
    version = _create_and_publish(client, popup, admin)
    bucket.reject_uploads = True
    body = _signing_body(version, _participant(attendee))
    response = _sign(client, popup, portal, body)
    assert response.is_success, response.text
    result = response.json()
    assert result["pdf_ready"] is False
    assert bucket.objects == {}
    (stored,) = _signatures(db, popup)
    assert str(stored.id) == result["id"]
    assert stored.content_sha256 == version["content_sha256"]
    assert stored.signer_human_id == human.id
    assert stored.esign_consent_at.utcoffset() is not None
    assert stored.signature_sha256 == sha256(b"Jamie Example").hexdigest()
    assert len(stored.record_digest) == len(stored.record_hmac) == 64
    assert stored.hmac_key_id == "test-key"
    sealed_digest = stored.record_digest
    assert (
        stored.record_hmac
        == hmac.digest(
            HMAC_SECRET.encode(), bytes.fromhex(sealed_digest), "sha256"
        ).hex()
    )
    assert stored.pdf_object_key is None
    assert stored.pdf_sha256 is None
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "signed"

    path = f"{BASE}/my/signatures/{result['id']}/pdf"
    assert client.get(path).status_code == 401
    for other in (unrelated, foreign):
        before = bucket.uploads
        assert client.get(path, headers=_human_auth(other)).status_code == 404
        assert bucket.uploads == before
    assert client.get(path, headers=portal).status_code == 503
    bucket.reject_uploads = False
    pdf = client.get(path, headers=portal, follow_redirects=False)
    assert pdf.status_code == 200, pdf.text
    assert pdf.headers["content-type"] == "application/pdf"
    assert "location" not in pdf.headers
    assert "no-store" in pdf.headers["cache-control"]
    assert pdf.content.startswith(b"%PDF-")
    assert b"/EmbeddedFiles" in pdf.content
    assert b"published-waiver.json" in pdf.content
    own_list = client.get(f"{BASE}/my", headers=portal).json()
    assert [row["id"] for row in own_list if row["popup_id"] == str(popup.id)] == [
        result["id"]
    ]
    other_list = client.get(f"{BASE}/my", headers=_human_auth(unrelated)).json()
    assert not other_list
    (archived,) = _signatures(db, popup)
    assert archived.pdf_object_key
    assert archived.pdf_object_key not in response.text
    assert bucket.objects == {archived.pdf_object_key: pdf.content}
    assert archived.pdf_sha256 == sha256(pdf.content).hexdigest()
    assert archived.record_digest == sealed_digest
    mail.assert_awaited_once()
    assert mail.await_args.kwargs == {"email": human.email, "confirmation": True}
    denied = client.get(path, headers=_human_auth(unrelated), follow_redirects=False)
    assert denied.status_code == 404
    assert "location" not in denied.headers

    # An existing archived PDF must not be silently regenerated after tampering.
    key, archived_digest = archived.pdf_object_key, archived.pdf_sha256
    bucket.objects[key] = pdf.content + b"\ncorrupted"
    before = bucket.uploads
    corrupt = client.get(path, headers=portal, follow_redirects=False)
    assert corrupt.status_code == 503
    assert key not in corrupt.text
    assert bucket.uploads == before
    (after,) = _signatures(db, popup)
    assert after.pdf_sha256 == archived_digest
    events = db.exec(
        select(WaiverAuditEvent.event).where(WaiverAuditEvent.popup_id == popup.id)
    ).all()
    assert sorted(events) == [
        "confirmation_delivery",
        "draft_create",
        "pdf_download",
        "publish",
        "sign",
    ]


@pytest.mark.usefixtures("waiver_io")
def test_door_read_does_not_scan_and_missing_waiver_does_not_block_check_in(
    client,
    db,
    signer,
    tenant_a,
    admin_token_tenant_a,
    check_in_controller_token_tenant_a,
):
    popup, human, attendee, ticket = signer
    unrelated_popup = _popup(db, tenant_a)
    disabled_popup = _popup(db, tenant_a, enabled=False)
    disabled_attendee = _attendee(db, disabled_popup, human_id=human.id)
    disabled_ticket = _ticket(db, _product(db, disabled_popup), disabled_attendee)
    product = db.get(Products, ticket.product_id)
    revoked = _ticket(db, product, attendee, revoked=True)
    unallocated = _ticket(db, product, payment_line=_payment_line(db, product, human))
    db.commit()
    _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    scanner = _auth(check_in_controller_token_tenant_a)
    kiosk = _kiosk_session(client, popup, scanner)
    door_url = f"{BASE}/{popup.id}/door"
    expected = {
        "attendee_id": str(attendee.id),
        "name": attendee.name,
        "category": None,
        "is_minor": None,
        "staff_review_required": True,
        "status": "missing",
        "required": True,
    }
    for params in (
        {"code": ticket.check_in_code.lower()},
        {"attendee_id": str(attendee.id)},
    ):
        response = client.post(door_url, headers=kiosk, json=params)
        assert response.status_code == 200, response.text
        assert response.json() == expected
    for rejected_code in (revoked.check_in_code, unallocated.check_in_code):
        assert (
            client.post(
                door_url, headers=kiosk, json={"code": rejected_code}
            ).status_code
            == 404
        )
    for wrong_popup, code in (
        (unrelated_popup, ticket.check_in_code),
        (disabled_popup, disabled_ticket.check_in_code),
    ):
        assert client.post(
            f"{BASE}/{wrong_popup.id}/door", headers=kiosk, json={"code": code}
        ).status_code in (401, 404)

    scans = (
        select(func.count()).select_from(CheckIn).where(CheckIn.popup_id == popup.id)
    )
    assert db.exec(scans).one() == 0
    check_in = client.post(
        f"/api/v1/attendees/check-in/{ticket.check_in_code}",
        headers=scanner,
        params={"popup_id": popup.id},
        json={"source": "qr"},
    )
    assert check_in.status_code == 200, check_in.text
    assert check_in.json()["total_scans"] == 1
    assert check_in.json()["waiver_status"] == "missing"
    assert check_in.json()["waiver_required"] is True
    assert db.exec(scans).one() == 1

    response = client.post(
        f"/api/v1/attendees/check-in/{disabled_ticket.check_in_code}",
        headers=scanner,
        params={"popup_id": disabled_popup.id},
        json={"source": "qr"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["total_scans"] == 1
    assert response.json()["waiver_status"] is None
    assert response.json()["waiver_required"] is None


@pytest.mark.usefixtures("waiver_io")
def test_identity_match_without_coverage_remains_missing(
    client, db, signer, admin_token_tenant_a
):
    popup, human, attendee, _ = signer
    record = WaiverLegacyRecord(
        tenant_id=popup.tenant_id,
        popup_id=popup.id,
        matched_attendee_id=attendee.id,
        source_waiver_id="synthetic-legacy-record",
        participant_key="a" * 64,
        source_data={},
    )
    db.add(record)
    db.commit()
    admin = _auth(admin_token_tenant_a)
    portal = _human_auth(human)
    _create_and_publish(client, popup, admin)
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "missing"

    record.matched_at = datetime.now(UTC)
    db.commit()
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "missing"
    cannot_cover = client.post(
        f"{BASE}/{popup.id}/legacy/{record.id}/coverage",
        headers=admin,
        json={
            "expected_attendee_id": str(attendee.id),
            "expected_approval_revision": str(record.approval_revision),
            "expected_archive_sha256": "0" * 64,
            "expected_cutoff_version_id": None,
        },
    )
    assert cannot_cover.status_code in (404, 409)
    changed = client.put(
        f"{BASE}/{popup.id}/template",
        headers=admin,
        json=_draft(intro="Read the revised rules."),
    )
    assert changed.is_success, changed.text
    current = _publish(client, popup, admin, requires_resign=True)
    assert _roster(client, popup, admin, status="legacy")["total"] == 0

    signed = _sign(
        client, popup, portal, _signing_body(current, _participant(attendee))
    )
    assert signed.is_success, signed.text
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "signed"
    assert _roster(client, popup, admin, status="legacy")["total"] == 0


def test_operator_reminders_and_kiosk_admin_void(
    client,
    db,
    signer,
    admin_token_tenant_a,
    operator_token_tenant_a,
    viewer_token_tenant_a,
    waiver_io,
):
    popup, human, attendee, _ = signer
    _, mail = waiver_io
    admin = _auth(admin_token_tenant_a)
    operator = _auth(operator_token_tenant_a)
    viewer = _auth(viewer_token_tenant_a)
    portal = _human_auth(human)
    version = _create_and_publish(client, popup, admin)
    path = f"{BASE}/{popup.id}"
    remind = f"{path}/attendees/{attendee.id}/remind"
    assert client.post(remind, headers=viewer).status_code == 403
    mail.assert_not_called()
    sent = client.post(remind, headers=operator)
    assert sent.status_code == 200, sent.text
    assert sent.json()["result"] == "sent"
    mail.assert_awaited_once()
    assert mail.await_args.kwargs == {"email": human.email, "confirmation": False}
    duplicate = client.post(remind, headers=operator)
    assert duplicate.status_code == 200, duplicate.text
    assert duplicate.json()["result"] == "recently_sent"
    mail.assert_awaited_once()

    (row,) = _roster(client, popup, viewer)["results"]
    assert set(row) == {
        "attendee_id",
        "name",
        "category",
        "is_minor",
        "email",
        "status",
        "required",
        "last_reminded_at",
    }
    assert row["last_reminded_at"] == sent.json()["last_reminded_at"]
    assert row["last_reminded_at"] is not None

    sign_at_kiosk = f"{path}/kiosk/{attendee.id}/sign"
    body = _signing_body(version, _participant(attendee))
    assert client.post(sign_at_kiosk, headers=viewer, json=body).status_code == 401
    kiosk = _kiosk_session(client, popup, operator)
    grant = _kiosk_handoff(client, popup, kiosk, attendee, version)
    mismatched = _signing_body(
        version, _participant(attendee) | {"attendee_id": str(uuid4())}
    )
    assert client.post(sign_at_kiosk, headers=grant, json=mismatched).status_code in (
        403,
        422,
    )
    signed = client.post(sign_at_kiosk, headers=grant, json=body)
    assert signed.is_success, signed.text
    receipt = signed.json()
    assert set(receipt) == {"id", "status"}
    assert receipt["status"] == "signed"
    (record,) = _signatures(db, popup)
    assert record.source == "kiosk"
    assert record.signer_user_id is not None
    assert record.signer_human_id is None
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "signed"

    detail = f"{path}/signatures/{receipt['id']}"
    assert client.get(detail, headers=viewer).status_code == 403
    assert client.get(detail, headers=operator).status_code == 200
    assert (
        client.post(
            f"{detail}/void", headers=operator, json={"reason": "Synthetic correction"}
        ).status_code
        == 403
    )
    voided = client.post(
        f"{detail}/void", headers=admin, json={"reason": "Synthetic correction"}
    )
    assert voided.is_success, voided.text
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "missing"
    events = db.exec(
        select(WaiverAuditEvent.event).where(WaiverAuditEvent.popup_id == popup.id)
    ).all()
    assert {
        "draft_create",
        "kiosk_sign",
        "publish",
        "reminder_sent",
        "signature_read",
        "void",
    } <= set(events)


@pytest.mark.usefixtures("waiver_io")
def test_published_settings_require_child_mark_and_keep_photo_opt_out(
    client, db, signer, admin_token_tenant_a
):
    popup, human, _, ticket = signer
    flow = provision_default_flow(db, popup)
    kid = AttendeeCategories(
        tenant_id=popup.tenant_id, popup_id=popup.id, sales_flow_id=flow.id, key="kid"
    )
    db.add(kid)
    db.flush()
    child = _attendee(
        db,
        popup,
        "Child Example",
        managed_by_human_id=human.id,
        category_id=kid.id,
        additional_data={"date_of_birth": CHILD_DOB},
    )
    _ticket(db, db.get(Products, ticket.product_id), child)
    db.commit()
    admin = _auth(admin_token_tenant_a)
    portal = _human_auth(human)
    draft = _draft()
    draft["settings"] = {
        "majority_age": 19,
        "require_child_signature": True,
        "photo_consent_enabled": True,
    }
    template_url = f"{BASE}/{popup.id}/template"
    created = client.post(template_url, headers=admin, json=draft)
    assert created.is_success, created.text
    version = _publish(client, popup, admin)
    assert version["content"]["settings"] == draft["settings"]
    unpublished = client.put(template_url, headers=admin, json=_draft())
    assert unpublished.is_success, unpublished.text

    output = BytesIO()
    image = Image.new("RGBA", (32, 16))
    ImageDraw.Draw(image).line([(2, 12), (8, 4), (20, 10)], fill="black", width=2)
    image.save(output, format="PNG")
    mark = {"kind": "drawn", "data": b64encode(output.getvalue()).decode("ascii")}
    participant = _participant(child, CHILD_DOB)
    body = _signing_body(version, participant) | {
        "guardian_name": "Jamie Example",
        "guardian_phone": "+12025550124",
        "guardian_attestation": True,
    }
    for incomplete in ({"photo_consent": False}, {"child_signature": mark}):
        rejected = _sign(
            client, popup, portal, body | {"participants": [participant | incomplete]}
        )
        assert rejected.status_code == 422, rejected.text

    complete = participant | {"photo_consent": False, "child_signature": mark}
    signed = _sign(client, popup, portal, body | {"participants": [complete]})
    assert signed.is_success, signed.text
    assert signed.json()["pdf_ready"] is True
    (stored,) = db.exec(
        select(WaiverSignatureParticipant).where(
            WaiverSignatureParticipant.signature_id == UUID(signed.json()["id"])
        )
    ).all()
    assert stored.photo_consent is False
    assert stored.child_signature_kind == "drawn"
    assert (
        stored.child_signature_sha256
        == sha256(b64decode(stored.child_signature_data)).hexdigest()
    )


def test_admin_can_create_first_draft_before_enabling(
    client, db, tenant_a, admin_token_tenant_a, viewer_token_tenant_a
):
    popup = _popup(db, tenant_a, enabled=False)
    created = client.post(
        f"{BASE}/{popup.id}/template", headers=_auth(admin_token_tenant_a), json=_draft()
    )
    assert created.status_code == 201, created.text
    viewer = _auth(viewer_token_tenant_a)
    response = client.get(f"{BASE}/{popup.id}/template", headers=viewer)
    assert response.status_code == 200, response.text
    draft = response.json()
    assert draft["id"] == created.json()["id"]
    assert draft["draft_content"] == _draft()["content"]
    assert draft["draft_content"]["pending_counsel_review"] is True
    assert draft["current_published_version_id"] is None
    assert popup.waivers_enabled is False
    versions = client.get(f"{BASE}/{popup.id}/template/versions", headers=viewer)
    assert versions.status_code == 200, versions.text
    assert versions.json() == []


@pytest.fixture
def tenant_waiver_reminder(db, tenant_a):
    template = EmailTemplates(
        tenant_id=tenant_a.id,
        template_type="waiver_reminder",
        subject="Reminder for {{ popup_name }}",
        html_content='<p><a href="{{ waivers_url }}">Review waiver</a></p>',
        is_active=True,
    )
    db.add(template)
    db.commit()
    yield
    db.rollback()
    db.delete(template)
    db.commit()


@pytest.mark.usefixtures("waiver_io", "tenant_waiver_reminder")
def test_waiver_emails_use_tenant_override_and_portal_only(
    client,
    signer,
    admin_token_tenant_a,
    operator_token_tenant_a,
    monkeypatch,
    sent_emails,
):
    popup, human, attendee, _ = signer
    monkeypatch.setattr("app.api.waiver.router.send_waiver_email", send_waiver_email)
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.test")
    monkeypatch.setattr(settings, "SENDER_EMAIL", "waivers@example.test")
    version = _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    reminder = client.post(
        f"{BASE}/{popup.id}/attendees/{attendee.id}/remind",
        headers=_auth(operator_token_tenant_a),
    )
    assert reminder.json()["result"] == "sent", reminder.text
    signed = _sign(
        client,
        popup,
        _human_auth(human),
        _signing_body(version, _participant(attendee)),
    )
    assert signed.is_success, signed.text
    (reminder_message, _), (confirmation_message, _) = sent_emails
    assert reminder_message["Subject"] == f"Reminder for {popup.name}"
    assert confirmation_message["Subject"] == f"Waiver signed for {popup.name}"
    for message in (reminder_message, confirmation_message):
        assert message["To"] == human.email
        assert all(
            part.get_content_disposition() != "attachment" for part in message.walk()
        )
        html = next(
            part for part in message.walk() if part.get_content_type() == "text/html"
        )
        assert f'/portal/{popup.slug}/waivers"'.encode() in html.get_payload(decode=True)


@pytest.mark.usefixtures("waiver_io")
def test_staff_config_and_roster_use_published_age_policy(
    client, db, tenant_a, tenant_b, admin_token_tenant_a, viewer_token_tenant_a
):
    popup = _popup(db, tenant_a)
    off = _popup(db, tenant_a, enabled=False)
    other_tenant = _popup(db, tenant_b)
    flow = provision_default_flow(db, popup)
    category = AttendeeCategories(
        tenant_id=tenant_a.id, popup_id=popup.id, sales_flow_id=flow.id, key="youth"
    )
    db.add(category)
    db.flush()
    eighteen = f"{datetime.now(UTC).year - 18}-01-01"
    adult = _attendee(
        db,
        popup,
        "Just Eighteen",
        category_id=category.id,
        additional_data={"date_of_birth": eighteen},
    )
    child = _attendee(
        db,
        popup,
        "Known Child",
        category_id=category.id,
        additional_data={"date_of_birth": CHILD_DOB},
    )
    _ticket(db, _product(db, popup), child)
    unknown = _attendee(
        db, popup, "Unknown Age", additional_data={"date_of_birth": "invalid"}
    )
    db.commit()
    viewer = _auth(viewer_token_tenant_a)
    admin = _auth(admin_token_tenant_a)
    config_url = f"{BASE}/{popup.id}/config"
    off_config = client.get(f"{BASE}/{off.id}/config", headers=viewer)
    assert off_config.status_code == 200, off_config.text
    assert off_config.json() == {"waivers_enabled": False, "published_version": None}
    assert (
        client.post(
            f"{BASE}/{off.id}/roster/search", headers=viewer, json={}
        ).status_code
        == 404
    )
    assert (
        client.get(f"{BASE}/{other_tenant.id}/config", headers=viewer).status_code
        == 404
    )
    assert client.get(config_url, headers=viewer).json() == {
        "waivers_enabled": True,
        "published_version": None,
    }
    assert all(
        row["is_minor"] is None for row in _roster(client, popup, viewer)["results"]
    )

    version = _create_and_publish(client, popup, admin)
    config = client.get(config_url, headers=viewer)
    assert config.status_code == 200, config.text
    assert config.json() == {
        "waivers_enabled": True,
        "published_version": {
            key: value for key, value in version.items() if key != "content"
        },
    }
    rows = {
        row["attendee_id"]: row for row in _roster(client, popup, viewer)["results"]
    }
    assert rows[str(adult.id)]["is_minor"] is False
    assert rows[str(child.id)]["is_minor"] is True
    assert rows[str(child.id)]["category"] == "youth"
    assert rows[str(unknown.id)]["is_minor"] is None
    assert rows[str(unknown.id)]["category"] is None
    assert all("date_of_birth" not in row for row in rows.values())
    kiosk = _kiosk_session(client, popup, admin)
    door = client.post(
        f"{BASE}/{popup.id}/door", headers=kiosk, json={"attendee_id": str(child.id)}
    )
    assert door.status_code == 200, door.text
    assert door.json() == {
        "attendee_id": str(child.id),
        "name": child.name,
        "category": "youth",
        "is_minor": True,
        "staff_review_required": True,
        "status": "missing",
        "required": True,
    }
    assert [
        row["attendee_id"]
        for row in _roster(client, popup, viewer, category="youth", is_minor=True)[
            "results"
        ]
    ] == [str(child.id)]
    assert [
        row["attendee_id"]
        for row in _roster(client, popup, viewer, category="youth", is_minor=False)[
            "results"
        ]
    ] == [str(adult.id)]

    export_url = f"{BASE}/{popup.id}/roster.csv"
    exported = client.post(
        export_url,
        headers=viewer,
        json={
            "search": child.name,
            "category": "youth",
            "is_minor": True,
            "limit": 1,
            "offset": 0,
        },
    )
    assert exported.status_code == 200, exported.text
    assert exported.text.splitlines()[0].endswith(",category,is_minor")
    assert eighteen not in exported.text and CHILD_DOB not in exported.text
    assert exported.headers["X-Total-Count"] == "1"
    assert child.name in exported.text and adult.name not in exported.text
    audit = db.exec(
        select(WaiverAuditEvent).where(
            WaiverAuditEvent.popup_id == popup.id,
            WaiverAuditEvent.event == "roster_export",
        )
    ).one()
    assert audit.event_metadata == {"row_count": "1"}
    assert client.get(export_url, headers=viewer).status_code == 405
    assert client.get(f"{BASE}/{popup.id}/roster", headers=viewer).status_code == 404
    update = client.put(
        f"{BASE}/{popup.id}/template",
        headers=admin,
        json=_draft() | {"settings": {"majority_age": 19}},
    )
    assert update.status_code == 200, update.text
    assert (
        _roster(client, popup, viewer, search=adult.name)["results"][0]["is_minor"]
        is False
    )
    _publish(client, popup, admin)
    assert (
        _roster(client, popup, viewer, search=adult.name)["results"][0]["is_minor"]
        is True
    )


@pytest.mark.usefixtures("waiver_io")
def test_scanner_login_token_can_search_read_and_sign_but_not_administer(
    client,
    db,
    signer,
    tenant_a,
    tenant_b,
    admin_token_tenant_a,
    viewer_token_tenant_a,
    monkeypatch,
):
    popup, _, attendee, ticket = signer
    disabled = _popup(db, tenant_a, enabled=False)
    other_popup = _popup(db, tenant_a)
    foreign_popup = _popup(db, tenant_b)
    _attendee(db, other_popup, attendee.name)
    _attendee(db, foreign_popup, attendee.name)
    controller = Users(
        tenant_id=tenant_a.id,
        email=f"kiosk-{uuid4().hex}@example.com",
        role=UserRole.CHECK_IN_CONTROLLER,
    )
    db.add(controller)
    db.commit()
    monkeypatch.setattr("app.api.auth.crud.check_rate_limit", lambda _: None)
    monkeypatch.setattr("app.api.auth.crud.is_redis_available", lambda: False)
    mail = AsyncMock(return_value=True)
    monkeypatch.setattr(EmailService, "send_login_code_user", mail)
    login = {"email": controller.email}
    assert client.post("/api/v1/auth/user/login", json=login).status_code == 404
    mail.assert_not_called()
    assert client.post("/api/v1/auth/scanner/login", json=login).status_code == 200
    mail.assert_awaited_once()
    session = client.post(
        "/api/v1/auth/scanner/authenticate",
        json=login | {"code": mail.await_args.kwargs["context"].auth_code},
    )
    assert session.status_code == 200
    scanner = _auth(session.json()["access_token"])
    version = _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    path = f"{BASE}/{popup.id}"
    kiosk = _kiosk_session(client, popup, scanner)

    search = {"search": attendee.name.lower()}
    found = client.post(f"{path}/kiosk/attendees", headers=kiosk, json=search)
    assert found.status_code == 200, found.text
    assert found.json() == [
        {
            "attendee_id": str(attendee.id),
            "name": attendee.name,
            "category": None,
            "status": "missing",
            "staff_review_required": True,
        }
    ]
    for invalid in ({"search": ""}, {"search": "ab", "limit": 21}, {"search": "  "}):
        assert (
            client.post(
                f"{path}/kiosk/attendees", headers=kiosk, json=invalid
            ).status_code
            == 422
        )
    assert (
        client.post(
            f"{path}/kiosk/attendees", headers=kiosk, json={"search": "%%"}
        ).json()
        == []
    )
    assert (
        client.post(
            f"{path}/kiosk/attendees",
            headers=_auth(viewer_token_tenant_a),
            json=search,
        ).status_code
        == 401
    )
    for wrong_popup in (disabled, foreign_popup):
        assert client.post(
            f"{BASE}/{wrong_popup.id}/kiosk/attendees",
            headers=kiosk,
            json=search,
        ).status_code in (401, 404)
    door = client.post(
        f"{path}/door", headers=kiosk, json={"code": ticket.check_in_code}
    )
    assert door.status_code == 200, door.text
    assert door.json()["name"] == attendee.name
    assert (
        client.post(f"{path}/roster/search", headers=scanner, json={}).status_code
        == 403
    )
    for suffix in ("config", "template", "legacy"):
        assert client.get(f"{path}/{suffix}", headers=scanner).status_code == 403
    assert (
        client.post(
            f"{path}/template/publish", headers=scanner, json={"requires_resign": True}
        ).status_code
        == 403
    )
    grant = _kiosk_handoff(client, popup, kiosk, attendee, version)
    current = client.get(f"{path}/kiosk/handoff", headers=grant)
    assert current.status_code == 200, current.text
    assert current.json()["version"] == version
    signed = client.post(
        f"{path}/kiosk/{attendee.id}/sign",
        headers=grant,
        json=_signing_body(version, _participant(attendee)),
    )
    assert signed.status_code == 201, signed.text
    assert signed.json()["status"] == "signed"
    assert set(signed.json()) == {"id", "status"}
    assert (
        client.get(
            f"{path}/signatures/{signed.json()['id']}", headers=scanner
        ).status_code
        == 403
    )
    assert client.post(f"{path}/legacy/import", headers=scanner).status_code == 403


@pytest.mark.usefixtures("waiver_io")
def test_editable_attendee_profile_cannot_change_signing_authority(
    client, db, signer, tenant_a, admin_token_tenant_a
):
    popup, manager, _, ticket = signer
    adult = _human(db, tenant_a)
    minor = _human(db, tenant_a)
    companion = _attendee(
        db,
        popup,
        "Linked Adult",
        human_id=adult.id,
        managed_by_human_id=manager.id,
        additional_data={"date_of_birth": ADULT_DOB},
    )
    linked_minor = _attendee(
        db,
        popup,
        "Linked Minor",
        human_id=minor.id,
        additional_data={"date_of_birth": CHILD_DOB},
    )
    for person in (companion, linked_minor):
        _ticket(db, db.get(Products, ticket.product_id), person)
    db.commit()
    version = _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    for actor, person, editable_dob in (
        (manager, companion, CHILD_DOB),
        (minor, linked_minor, ADULT_DOB),
    ):
        headers = _human_auth(actor)
        edited = client.patch(
            f"/api/v1/attendees/my/popup/{popup.id}/{person.id}",
            headers=headers,
            json={"additional_data": {"date_of_birth": editable_dob}},
        )
        assert edited.status_code == 200, edited.text
        db.refresh(person)
        assert person.additional_data["date_of_birth"] == editable_dob
        assert person.waiver_authority_dob.isoformat() != editable_dob
        body = _signing_body(version, _participant(person, editable_dob))
        if actor.id == manager.id:
            body |= {
                "guardian_name": manager.first_name,
                "guardian_phone": "+12025550124",
                "guardian_attestation": True,
            }
        response = _sign(client, popup, headers, body)
        assert response.status_code == 403, response.text
    assert _signatures(db, popup) == []


def test_retries_do_not_repeat_pdf_or_email_and_body_is_private(
    client, db, signer, admin_token_tenant_a, waiver_io
):
    popup, human, attendee, _ = signer
    bucket, mail = waiver_io
    version = _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    portal = _human_auth(human)
    draft = _signing_body(version, _participant(attendee))
    private_value = "Synthetic Private Input"
    for bad in (
        {"esign_consent": False, "signature": {"kind": "typed", "data": private_value}},
        {private_value: private_value},
        {"acknowledgments": {private_value: "invalid"}},
    ):
        invalid = _sign(client, popup, portal, draft | bad)
        assert invalid.status_code == 422, invalid.text
        assert invalid.headers["cache-control"] == "private, no-store"
        assert private_value not in invalid.text
        assert all(
            set(detail) == {"loc", "msg", "type"} for detail in invalid.json()["detail"]
        )
    oversized = client.post(
        f"{BASE}/my/{popup.slug}/sign",
        headers=portal | {"Content-Type": "application/json"},
        content=iter((b" " * (1024 * 1024), b" " * (1024 * 1024), b"{}")),
    )
    assert oversized.status_code == 413, oversized.text
    assert oversized.headers["cache-control"] == "private, no-store"
    first = _sign(client, popup, portal, draft)
    retry = _sign(client, popup, portal, draft)
    assert first.status_code == retry.status_code == 201
    assert first.json() == retry.json()
    assert first.headers["cache-control"] == "private, no-store"
    assert len(_signatures(db, popup)) == bucket.uploads == 1
    mail.assert_awaited_once()


def test_archive_manifest_detects_replaced_metadata(
    client, db, signer, admin_token_tenant_a, waiver_io
):
    popup, human, attendee, _ = signer
    bucket, _ = waiver_io
    version = _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    portal = _human_auth(human)
    created = _sign(
        client, popup, portal, _signing_body(version, _participant(attendee))
    )
    assert created.status_code == 201, created.text
    signature_id = UUID(created.json()["id"])
    other = b"%PDF-1.4\nsynthetic replacement\n%%EOF\n"
    key = "private/synthetic/incorrect.pdf"
    bucket.objects[key] = other
    change = text(
        "UPDATE waiver_signatures SET pdf_object_key = :key, pdf_sha256 = :digest WHERE id = :id"
    )
    params = {"id": signature_id, "key": key, "digest": sha256(other).hexdigest()}
    with pytest.raises(IntegrityError), db.begin_nested():
        db.execute(change, params)
    # Even after an out-of-band restore that bypasses triggers, neither the
    # replacement key nor its matching digest will verify for this execution.
    db.execute(
        text("ALTER TABLE waiver_signatures DISABLE TRIGGER waiver_freeze_archive")
    )
    db.execute(change, params)
    db.execute(
        text("ALTER TABLE waiver_signatures ENABLE TRIGGER waiver_freeze_archive")
    )
    db.commit()
    download = client.get(f"{BASE}/my/signatures/{signature_id}/pdf", headers=portal)
    assert download.status_code == 503, download.text
    assert key not in download.text


def test_signing_and_reminder_delivery_limits(
    client,
    db,
    signer,
    admin_token_tenant_a,
    operator_token_tenant_a,
    operator_user_tenant_a,
    waiver_io,
):
    popup, human, attendee, _ = signer
    bucket, mail = waiver_io
    version = _create_and_publish(client, popup, _auth(admin_token_tenant_a))
    path = f"{BASE}/{popup.id}"
    mail.return_value = False
    response = client.post(
        f"{path}/attendees/{attendee.id}/remind",
        headers=_auth(operator_token_tenant_a),
    )
    assert response.status_code == 200, response.text
    assert response.json()["result"] == "not_sent"
    (failure,) = db.exec(
        select(WaiverAuditEvent).where(
            WaiverAuditEvent.popup_id == popup.id,
            WaiverAuditEvent.event == "reminder_failed",
        )
    ).all()
    assert failure.event_metadata == {"outcome": "failed"}
    assert failure.ip is None
    for event, count, actor in (
        ("sign", 12, {"actor_human_id": human.id}),
        ("reminder_failed", 19, {"actor_user_id": operator_user_tenant_a.id}),
    ):
        for _ in range(count):
            db.add(
                WaiverAuditEvent(
                    tenant_id=popup.tenant_id,
                    popup_id=popup.id,
                    entity_type="attendee",
                    entity_id=attendee.id,
                    event=event,
                    event_metadata={},
                    **actor,
                )
            )
    db.commit()
    assert (
        client.post(
            f"{path}/attendees/{attendee.id}/remind",
            headers=_auth(operator_token_tenant_a),
        ).status_code
        == 429
    )
    assert (
        _sign(
            client,
            popup,
            _human_auth(human),
            _signing_body(version, _participant(attendee)),
        ).status_code
        == 429
    )
    assert bucket.uploads == 0
    mail.assert_awaited_once()


def test_privileged_extra_participant_does_not_confer_native_clearance(
    client,
    db,
    signer,
    admin_token_tenant_a,
    viewer_token_tenant_a,
    waiver_io,
    monkeypatch,
    waiver_security_events,
):
    popup, human, attendee, ticket = signer
    admin = _auth(admin_token_tenant_a)
    viewer = _auth(viewer_token_tenant_a)
    portal = _human_auth(human)
    second = _attendee(db, popup, "Synthetic second attendee")
    db.commit()
    version = _create_and_publish(client, popup, admin)
    body = _signing_body(version, _participant(attendee))
    created = _sign(client, popup, portal, body)
    assert created.status_code == 201
    verify = Mock(wraps=coverage.verify_execution_metadata)
    monkeypatch.setattr(coverage, "verify_execution_metadata", verify)
    assert _roster(client, popup, viewer, status="signed")["total"] == 1
    verify.assert_called_once()
    assert _roster(client, popup, viewer, status="signed")["total"] == 1
    verify.assert_called_once()  # An unchanged proof was actually reused.

    (signature,) = _signatures(db, popup)
    original_stamp = db.exec(
        select(WaiverSignatureParticipant.proof_revision).where(
            WaiverSignatureParticipant.signature_id == signature.id
        )
    ).one()
    db.add(
        WaiverSignatureParticipant(
            tenant_id=popup.tenant_id,
            popup_id=popup.id,
            signature_id=signature.id,
            attendee_id=second.id,
            proof_revision=original_stamp,
            role="self",
            legal_name=second.name,
            date_of_birth=datetime.fromisoformat(ADULT_DOB).date(),
            age_at_signing=35,
        )
    )
    db.commit()
    assert (
        db.exec(
            select(WaiverSignatureParticipant.proof_revision).where(
                WaiverSignatureParticipant.signature_id == signature.id,
                WaiverSignatureParticipant.attendee_id == second.id,
            )
        ).one()
        != original_stamp
    )

    bucket, mail = waiver_io
    monkeypatch.setattr(
        bucket,
        "download_bytes",
        lambda *args, **kwargs: pytest.fail("status read an archive"),
    )
    assert _roster(client, popup, viewer, status="signed")["total"] == 1
    assert verify.call_count == 2  # The changed participant invalidated the warm shard.
    assert _roster(client, popup, viewer, status="missing")["total"] == 1
    assert verify.call_count == 2
    assert (
        client.get(
            f"{BASE}/{popup.id}/attendees/{second.id}/signatures", headers=admin
        ).json()
        == []
    )
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "signed"
    kiosk = _kiosk_session(client, popup, admin)
    response = client.post(
        f"{BASE}/{popup.id}/door", headers=kiosk, json={"attendee_id": str(attendee.id)}
    )
    assert response.status_code == 200 and response.json()["status"] == "signed"
    scan = client.post(
        f"/api/v1/attendees/check-in/{ticket.check_in_code}",
        params={"popup_id": str(popup.id)},
        headers=admin,
        json={"source": "qr"},
    )
    assert scan.status_code == 200 and scan.json()["waiver_status"] == "signed"
    assert _sign(client, popup, portal, body).json() == created.json()
    assert len(_signatures(db, popup)) == bucket.uploads == 1
    mail.assert_awaited_once()

    assert waiver_security_events == [
        {
            "waiver_event": "unsealed_participant_ignored",
            "waiver_entity_id": str(signature.id),
        }
    ]


def test_portal_changed_submission_conflicts_and_void_allows_identical_resign(
    client,
    db,
    signer,
    admin_token_tenant_a,
    waiver_io,
):
    popup, human, attendee, _ = signer
    admin = _auth(admin_token_tenant_a)
    portal = _human_auth(human)
    version = _create_and_publish(client, popup, admin)
    body = _signing_body(version, _participant(attendee))
    first = _sign(client, popup, portal, body)
    assert first.status_code == 201
    assert _sign(client, popup, portal, body).json() == first.json()
    changed = _sign(
        client,
        popup,
        portal,
        body | {"signature": {"kind": "typed", "data": "Another mark"}},
    )
    assert changed.status_code == 409
    assert changed.json()["detail"]["code"] == "already_signed"
    first_id = first.json()["id"]
    voided = client.post(
        f"{BASE}/{popup.id}/signatures/{first_id}/void",
        headers=admin,
        json={"reason": "Synthetic correction"},
    )
    assert voided.status_code == 200
    replacement = _sign(client, popup, portal, body)
    assert replacement.status_code == 201, replacement.text
    assert replacement.json()["id"] != first_id
    assert _sign(client, popup, portal, body).json() == replacement.json()
    records = _signatures(db, popup)
    assert (
        len(records) == 2 and sum(record.voided_at is None for record in records) == 1
    )
    assert waiver_io[0].uploads == waiver_io[1].await_count == 2
