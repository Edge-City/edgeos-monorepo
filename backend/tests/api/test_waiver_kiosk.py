from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from threading import Barrier
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from sqlmodel import select

from app.api.attendee_category.models import AttendeeCategories
from app.api.shared.enums import UserRole
from app.api.user.models import Users
from app.api.waiver import kiosk
from app.api.waiver.kiosk_models import WaiverKioskGrant, WaiverKioskSession
from app.api.waiver.models import WaiverAuditEvent
from app.core.security import create_access_token, decode_access_token
from app.services.email.service import EmailService
from tests._flow_helpers import provision_default_flow
from tests.api import test_waivers as waiver_fixtures
from tests.api.test_waivers import (
    ADULT_DOB,
    BASE,
    CHILD_DOB,
    _attendee,
    _auth,
    _draft,
    _human,
    _participant,
    _popup,
    _product,
    _signatures,
    _signing_body,
    _ticket,
)

signer = waiver_fixtures.signer
waiver_io = waiver_fixtures.waiver_io

pytestmark = pytest.mark.usefixtures("waiver_io")

PIN = "037194"


@pytest.fixture
def scanner_login(client, db, tenant_a, monkeypatch):
    scanner = Users(
        email=f"kiosk-{uuid4().hex}@example.com",
        tenant_id=tenant_a.id,
        role=UserRole.CHECK_IN_CONTROLLER,
    )
    db.add(scanner)
    db.commit()
    monkeypatch.setattr("app.api.auth.crud.check_rate_limit", lambda _: None)
    monkeypatch.setattr("app.api.auth.crud.is_redis_available", lambda: False)
    mail = AsyncMock(return_value=True)
    monkeypatch.setattr(EmailService, "send_login_code_user", mail)
    login = {"email": scanner.email}
    assert client.post("/api/v1/auth/scanner/login", json=login).status_code == 200
    response = client.post(
        "/api/v1/auth/scanner/authenticate",
        json=login | {"code": mail.await_args.kwargs["context"].auth_code},
    )
    assert response.status_code == 200, response.text
    return _auth(response.json()["access_token"]), scanner.id


@pytest.fixture
def setup_kiosk(client, signer, scanner_login, admin_token_tenant_a):
    popup, _, attendee, ticket = signer
    scanner, scanner_id = scanner_login
    admin = _auth(admin_token_tenant_a)
    path = f"{BASE}/{popup.id}"
    draft = client.post(f"{path}/template", headers=admin, json=_draft())
    assert draft.is_success, draft.text
    version = _publish(client, path, admin, draft.json())
    response = client.post(f"{path}/kiosk/session", headers=scanner, json={"pin": PIN})
    assert response.status_code == 201, response.text
    assert response.headers["Cache-Control"] == "private, no-store"
    session = response.json()
    assert session["version"] == version
    assert set(session) == {"token", "expires_at", "unlocked_until", "version"}
    return path, session, version, attendee, ticket, scanner_id


def _publish(client, path, headers, draft):
    response = client.post(
        f"{path}/template/publish",
        headers=headers,
        json={"expected_draft_sha256": draft["draft_sha256"], "requires_resign": False},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _select(client, path, headers, version, attendee):
    return client.post(
        f"{path}/kiosk/handoff",
        headers=headers,
        json={
            "attendee_id": str(attendee.id),
            "version_id": version["id"],
            "content_sha256": version["content_sha256"],
        },
    )


def _handoff(client, path, headers, version, attendee):
    response = _select(client, path, headers, version, attendee)
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"grant", "expires_at"}
    return _auth(body["grant"])


def _lookup(client, path, headers):
    return client.post(
        f"{path}/kiosk/attendees", headers=headers, json={"search": "Jamie"}
    )


def _unlock(client, path, headers, pin=PIN):
    return client.post(f"{path}/kiosk/unlock", headers=headers, json={"pin": pin})


def test_kiosk_restricts_audience_scope_and_attendee_data(
    client,
    db,
    signer,
    setup_kiosk,
    scanner_login,
    tenant_a,
    tenant_b,
    viewer_token_tenant_a,
    admin_api_key_factory,
):
    path, session, version, selected, ticket, scanner_id = setup_kiosk
    popup, *_ = signer
    scanner, _ = scanner_login
    headers = _auth(session["token"])
    local_popup = _popup(db, tenant_a)
    foreign_popup = _popup(db, tenant_b)
    disabled = _popup(db, tenant_a, enabled=False)
    excluded = _attendee(db, popup, "Jamie No Admission")
    revoked = _attendee(db, popup, "Jamie Revoked")
    _ticket(db, _product(db, popup), revoked, revoked=True)
    inactive = _attendee(db, popup, "Jamie Inactive")
    _ticket(db, _product(db, popup, active=False), inactive)
    sibling = _attendee(db, local_popup, "Jamie Sibling")
    sibling_ticket = _ticket(db, _product(db, local_popup), sibling)
    _ticket(
        db, _product(db, foreign_popup), _attendee(db, foreign_popup, "Jamie Foreign")
    )
    selected.waiver_authority_dob = date.fromisoformat(ADULT_DOB)
    db.commit()

    for bad in ({}, _auth("wks_" + "x" * 43), scanner):
        assert _lookup(client, path, bad).status_code == 401
    _, api_key = admin_api_key_factory(scopes=["attendees:read"])
    for bad in (_auth(viewer_token_tenant_a), _auth(api_key), headers):
        response = client.post(f"{path}/kiosk/session", headers=bad, json={"pin": PIN})
        assert response.status_code in (401, 403)
    rejected_pin = "synthetic-private-pin"
    invalid = client.post(
        f"{path}/kiosk/session", headers=scanner, json={"pin": rejected_pin}
    )
    assert invalid.status_code == 422 and rejected_pin not in invalid.text
    for wrong_popup in (local_popup, foreign_popup, disabled):
        wrong = f"{BASE}/{wrong_popup.id}"
        assert _lookup(client, wrong, headers).status_code == 401
    for wrong_popup in (foreign_popup, disabled):
        response = client.post(
            f"{BASE}/{wrong_popup.id}/kiosk/session",
            headers=scanner,
            json={"pin": PIN},
        )
        assert response.status_code == 404
    assert client.get(f"{path}/kiosk/attendees", headers=scanner).status_code == 405
    assert client.get(f"{path}/door", headers=scanner).status_code == 405
    assert (
        client.post(f"{path}/roster/search", headers=headers, json={}).status_code
        == 401
    )

    found = _lookup(client, path, headers)
    assert found.status_code == 200, found.text
    assert found.json() == [
        {
            "attendee_id": str(selected.id),
            "name": selected.name,
            "category": None,
            "status": "missing",
            "staff_review_required": True,
        }
    ]
    for body in (
        {"code": ticket.check_in_code.lower()},
        {"attendee_id": str(selected.id)},
    ):
        door = client.post(f"{path}/door", headers=headers, json=body)
        assert door.status_code == 200, door.text
        assert set(door.json()) == {
            "attendee_id",
            "name",
            "category",
            "is_minor",
            "staff_review_required",
            "required",
            "status",
        }
        # The attendee had no DOB at creation; direct updates cannot fill the snapshot.
        assert door.json()["is_minor"] is None
        assert ADULT_DOB not in door.text and ticket.check_in_code not in door.text
    for body in (
        {"code": sibling_ticket.check_in_code},
        {"attendee_id": str(sibling.id)},
    ):
        assert (
            client.post(f"{path}/door", headers=headers, json=body).status_code == 404
        )
    assert _select(client, path, headers, version, excluded).status_code == 409
    row = db.exec(
        select(WaiverKioskSession).where(
            WaiverKioskSession.issuer_user_id == scanner_id
        )
    ).one()
    assert row.token_digest == sha256(session["token"].encode()).hexdigest()
    assert (
        len(row.pin_salt) == 32 and len(row.pin_digest) == 64 and PIN != row.pin_digest
    )


def test_kiosk_grant_is_single_use_and_never_reopens_selection(
    client,
    db,
    signer,
    scanner_login,
    setup_kiosk,
    waiver_io,
    tenant_a,
):
    popup, *_ = signer
    path, session, version, attendee, ticket, scanner_id = setup_kiosk
    other = _attendee(db, popup, "Jamie Other")
    _ticket(db, _product(db, popup), other)
    db.commit()
    sibling = _popup(db, tenant_a)
    scanner, _ = scanner_login
    kiosk_headers = _auth(session["token"])
    body = _signing_body(version, _participant(attendee))
    url = f"{path}/kiosk/{attendee.id}/sign"
    assert client.post(url, headers=scanner, json=body).status_code == 401
    assert client.post(url, headers=kiosk_headers, json=body).status_code == 401
    grant = _handoff(client, path, kiosk_headers, version, attendee)
    handoff_url = f"{path}/kiosk/handoff"
    assert _lookup(client, path, kiosk_headers).status_code == 423
    assert _lookup(client, path, grant).status_code == 401
    assert client.get(handoff_url, headers=kiosk_headers).status_code == 401
    assert (
        client.get(f"{BASE}/{sibling.id}/kiosk/handoff", headers=grant).status_code
        == 401
    )
    loaded = client.get(handoff_url, headers=grant)
    assert loaded.status_code == 200, loaded.text
    assert loaded.headers["Cache-Control"] == "private, no-store"
    assert loaded.json() == {
        "version": version,
        "attendee": {
            "attendee_id": str(attendee.id),
            "name": attendee.name,
            "category": None,
            "is_minor": None,
            "staff_review_required": True,
            "required": True,
            "status": "missing",
        },
    }
    assert ticket.check_in_code not in loaded.text
    wrong_path = client.post(f"{path}/kiosk/{other.id}/sign", headers=grant, json=body)
    assert wrong_path.status_code == 401
    wrong_attendee = client.post(
        url, headers=grant, json=_signing_body(version, _participant(other))
    )
    assert wrong_attendee.status_code == 422
    wrong_hash = client.post(
        url, headers=grant, json=body | {"content_sha256": "0" * 64}
    )
    assert wrong_hash.status_code == 409
    assert client.post(f"{handoff_url}/cancel", headers=grant).status_code == 204
    assert client.get(handoff_url, headers=grant).status_code == 401
    assert client.post(url, headers=grant, json=body).status_code == 401
    assert _lookup(client, path, kiosk_headers).status_code == 423
    assert _unlock(client, path, kiosk_headers, "765432").status_code == 403
    assert _lookup(client, path, kiosk_headers).status_code == 423
    assert _unlock(client, path, kiosk_headers).status_code == 200
    grant = _handoff(client, path, kiosk_headers, version, attendee)
    barrier = Barrier(2, timeout=10)

    def sign():
        barrier.wait()
        return client.post(url, headers=grant, json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(sign)
        second = pool.submit(sign)
        results = sorted(
            (first.result(), second.result()), key=lambda item: item.status_code
        )
    assert [result.status_code for result in results] == [201, 401]
    assert set(results[0].json()) == {"id", "status"}
    assert results[0].json()["status"] == "signed"
    signatures = _signatures(db, popup)
    assert len(signatures) == 1 and signatures[0].signer_user_id == scanner_id
    bucket, mail = waiver_io
    assert bucket.uploads == 1
    mail.assert_awaited_once()
    assert mail.await_args.kwargs == {"email": attendee.email, "confirmation": True}
    stored = db.exec(
        select(WaiverKioskGrant).where(WaiverKioskGrant.attendee_id == attendee.id)
    ).one()
    assert stored.consumed_at is not None
    assert client.get(handoff_url, headers=grant).status_code == 401
    assert _lookup(client, path, kiosk_headers).status_code == 423
    assert _unlock(client, path, kiosk_headers).status_code == 200
    remaining = _lookup(client, path, kiosk_headers)
    assert remaining.status_code == 200
    assert {row["attendee_id"] for row in remaining.json()} == {str(other.id)}


def test_kiosk_inactivity_grant_expiration_and_pin_attempts(
    client,
    setup_kiosk,
    monkeypatch,
):
    path, session, version, attendee, _, _ = setup_kiosk
    headers = _auth(session["token"])
    now = datetime.now(UTC)
    monkeypatch.setattr(kiosk, "_now", lambda: now)
    now += timedelta(minutes=3)
    assert _lookup(client, path, headers).status_code == 423
    assert _unlock(client, path, headers).status_code == 200
    grant = _handoff(client, path, headers, version, attendee)
    now += timedelta(minutes=11)
    expired = client.get(f"{path}/kiosk/handoff", headers=grant)
    assert (
        expired.status_code == 401
        and expired.json()["detail"]["code"] == "grant_expired"
    )
    assert _lookup(client, path, headers).status_code == 423
    for _ in range(4):
        assert _unlock(client, path, headers, "765432").status_code == 403
    assert _unlock(client, path, headers, "765432").status_code == 429
    assert _unlock(client, path, headers).status_code == 401
    assert _lookup(client, path, headers).status_code == 401


def test_kiosk_revocation_and_absolute_expiry(
    client, setup_kiosk, scanner_login, monkeypatch
):
    path, session, version, attendee, _, _ = setup_kiosk
    headers = _auth(session["token"])
    grant = _handoff(client, path, headers, version, attendee)
    assert client.post(f"{path}/kiosk/revoke", headers=grant).status_code == 401
    assert client.post(f"{path}/kiosk/revoke", headers=headers).status_code == 204
    assert client.get(f"{path}/kiosk/handoff", headers=grant).status_code == 401
    assert _unlock(client, path, headers).status_code == 401
    scanner, _ = scanner_login
    fresh = client.post(f"{path}/kiosk/session", headers=scanner, json={"pin": PIN})
    assert fresh.status_code == 201
    fresh_headers = _auth(fresh.json()["token"])
    now = datetime.fromisoformat(fresh.json()["expires_at"]) + timedelta(seconds=1)
    monkeypatch.setattr(kiosk, "_now", lambda: now)
    assert _unlock(client, path, fresh_headers).status_code == 401


def test_kiosk_rate_limit_counts_door_misses_and_survives_unlock(
    client,
    setup_kiosk,
    monkeypatch,
):
    path, session, _, _, _, _ = setup_kiosk
    headers = _auth(session["token"])
    now = datetime.now(UTC)
    monkeypatch.setattr(kiosk, "_now", lambda: now)
    for _ in range(19):
        assert (
            client.post(
                f"{path}/door", headers=headers, json={"code": "EXAMPLE"}
            ).status_code
            == 404
        )
    assert _lookup(client, path, headers).status_code == 200
    assert _unlock(client, path, headers).status_code == 200
    throttled = _lookup(client, path, headers)
    assert throttled.status_code == 429 and throttled.headers["Retry-After"] == "60"
    now += timedelta(minutes=1)
    assert _lookup(client, path, headers).status_code == 200


def test_kiosk_grant_fails_after_publication_and_unlock_clears_it(
    client,
    setup_kiosk,
    admin_token_tenant_a,
):
    path, session, version, attendee, _, _ = setup_kiosk
    headers = _auth(session["token"])
    grant = _handoff(client, path, headers, version, attendee)
    admin = _auth(admin_token_tenant_a)
    draft = client.put(
        f"{path}/template", headers=admin, json=_draft(title="Updated waiver")
    )
    assert draft.is_success, draft.text
    published = _publish(client, path, admin, draft.json())
    assert published["id"] != version["id"]
    assert client.get(f"{path}/kiosk/handoff", headers=grant).status_code == 409
    response = client.post(
        f"{path}/kiosk/{attendee.id}/sign",
        headers=grant,
        json=_signing_body(version, _participant(attendee)),
    )
    assert response.status_code == 409
    assert _lookup(client, path, headers).status_code == 423
    unlocked = _unlock(client, path, headers)
    assert unlocked.status_code == 200 and unlocked.json()["version"] == published
    assert client.get(f"{path}/kiosk/handoff", headers=grant).status_code == 401


def test_staff_review_flag_for_unknown_kid_and_linked_minor(
    client,
    db,
    signer,
    setup_kiosk,
    tenant_a,
):
    popup, *_ = signer
    minor_human = _human(db, tenant_a)
    path, session, *_ = setup_kiosk
    flow = provision_default_flow(db, popup)
    kid = AttendeeCategories(
        tenant_id=popup.tenant_id, popup_id=popup.id, sales_flow_id=flow.id, key="kid"
    )
    db.add(kid)
    db.flush()
    product = _product(db, popup)
    headers = _auth(session["token"])
    expected = {}
    for label, fields, needs_review in (
        ("Kid", {"category_id": kid.id}, True),
        ("Unknown", {}, True),
        (
            "Minor",
            {
                "human_id": minor_human.id,
                "additional_data": {"date_of_birth": CHILD_DOB},
            },
            True,
        ),
        ("Adult", {"additional_data": {"date_of_birth": ADULT_DOB}}, False),
    ):
        attendee = _attendee(db, popup, f"Review {label}", **fields)
        _ticket(db, product, attendee)
        expected[str(attendee.id)] = needs_review
    db.commit()
    found = client.post(
        f"{path}/kiosk/attendees", headers=headers, json={"search": "Review"}
    )
    assert found.status_code == 200, found.text
    assert {
        row["attendee_id"]: row["staff_review_required"] for row in found.json()
    } == expected
    for attendee_id, needs_review in expected.items():
        door = client.post(
            f"{path}/door", headers=headers, json={"attendee_id": attendee_id}
        )
        assert door.status_code == 200
        assert door.json()["staff_review_required"] is needs_review


def test_kiosk_dob_mismatches_consume_only_that_grant(
    client,
    db,
    signer,
    setup_kiosk,
):
    popup, *_ = signer
    path, session, version, *_ = setup_kiosk
    attendee = _attendee(db, popup, additional_data={"date_of_birth": ADULT_DOB})
    _ticket(db, _product(db, popup), attendee)
    db.commit()
    headers = _auth(session["token"])
    grant = _handoff(client, path, headers, version, attendee)
    url = f"{path}/kiosk/{attendee.id}/sign"
    wrong = _signing_body(version, _participant(attendee, "1990-06-16"))
    for expected in (422, 422, 401):
        response = client.post(url, headers=grant, json=wrong)
        assert response.status_code == expected, response.text
        if expected == 401:
            assert response.json()["detail"]["code"] == "dob_attempts_exhausted"
    spent = client.get(f"{path}/kiosk/handoff", headers=grant)
    assert (
        spent.status_code == 401 and spent.json()["detail"]["code"] == "grant_expired"
    )
    locked = _lookup(client, path, headers)
    assert (
        locked.status_code == 423
        and locked.json()["detail"]["code"] == "review_changed"
    )
    right = _signing_body(version, _participant(attendee))
    assert client.post(url, headers=grant, json=right).status_code == 401
    row = db.exec(
        select(WaiverKioskGrant).where(WaiverKioskGrant.attendee_id == attendee.id)
    ).one()
    assert row.failed_dob_attempts == 3 and row.consumed_at is not None
    assert _signatures(db, popup) == []
    assert _unlock(client, path, headers).status_code == 200
    fresh = _handoff(client, path, headers, version, attendee)
    assert client.post(url, headers=fresh, json=right).status_code == 201


@pytest.mark.parametrize("outcome", ["sent", "failed", "no_email"])
def test_kiosk_confirmation_after_commit(client, db, setup_kiosk, waiver_io, outcome):
    path, session, version, attendee, _, scanner_id = setup_kiosk
    attendee.email = None if outcome == "no_email" else "door@example.com"
    db.commit()
    _, mail = waiver_io
    if outcome == "failed":
        mail.side_effect = OSError("SMTP unavailable")
    grant = _handoff(client, path, _auth(session["token"]), version, attendee)
    url = f"{path}/kiosk/{attendee.id}/sign"
    body = _signing_body(version, _participant(attendee))
    response = client.post(url, headers=grant, json=body)
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "signed"
    assert client.post(url, headers=grant, json=body).status_code == 401
    if outcome == "no_email":
        mail.assert_not_called()
    else:
        mail.assert_awaited_once()
        assert mail.await_args.kwargs == {
            "email": "door@example.com",
            "confirmation": True,
        }
    event = db.exec(
        select(WaiverAuditEvent).where(
            WaiverAuditEvent.entity_id == response.json()["id"],
            WaiverAuditEvent.event == "confirmation_delivery",
        )
    ).one()
    assert event.actor_user_id == scanner_id
    assert event.event_metadata == {"outcome": outcome}


def test_fresh_kiosk_grant_never_returns_a_voided_receipt(
    client,
    db,
    signer,
    setup_kiosk,
    admin_token_tenant_a,
):
    popup, *_ = signer
    path, session, version, attendee, *_ = setup_kiosk
    headers = _auth(session["token"])
    url = f"{path}/kiosk/{attendee.id}/sign"
    body = _signing_body(version, _participant(attendee))
    first = client.post(
        url, headers=_handoff(client, path, headers, version, attendee), json=body
    )
    assert first.status_code == 201
    first_id = first.json()["id"]
    response = client.post(
        f"{path}/signatures/{first_id}/void",
        headers=_auth(admin_token_tenant_a),
        json={"reason": "Synthetic correction"},
    )
    assert response.status_code == 200, response.text
    assert _unlock(client, path, headers).status_code == 200
    next_grant = _handoff(client, path, headers, version, attendee)
    result = client.post(url, headers=next_grant, json=body)
    assert result.status_code == 201 and result.json()["id"] != first_id
    evidence = _signatures(db, popup)
    assert len(evidence) == len({record.submission_sha256 for record in evidence}) == 2


def test_scanner_bootstrap_requires_fresh_login_but_existing_checkin_still_works(
    client,
    signer,
    setup_kiosk,
    scanner_login,
    admin_user_tenant_a,
    monkeypatch,
):
    popup, *_ = signer
    path, _, _, _, ticket, _ = setup_kiosk
    scanner, _ = scanner_login
    staff_scanner = _auth(
        create_access_token(
            admin_user_tenant_a.id, token_type="user", scanner_session=True
        )
    )
    staff = _auth(create_access_token(admin_user_tenant_a.id, token_type="user"))
    issued = decode_access_token(scanner["Authorization"].split()[1])
    assert issued.scanner_session and issued.iat is not None
    now = issued.iat + timedelta(minutes=14)
    monkeypatch.setattr(kiosk, "_now", lambda: now)
    for token in (scanner, staff_scanner):
        assert (
            client.post(
                f"{path}/kiosk/session", headers=token, json={"pin": PIN}
            ).status_code
            == 201
        )
    now += timedelta(minutes=2)
    for token in (scanner, staff_scanner):
        assert (
            client.post(
                f"{path}/kiosk/session", headers=token, json={"pin": PIN}
            ).status_code
            == 401
        )
    assert (
        client.post(
            f"{path}/kiosk/session", headers=staff, json={"pin": PIN}
        ).status_code
        == 201
    )
    scan = client.post(
        f"/api/v1/attendees/check-in/{ticket.check_in_code}",
        headers=scanner,
        params={"popup_id": str(popup.id)},
        json={"source": "qr"},
    )
    assert scan.status_code == 200 and scan.json()["total_scans"] == 1
