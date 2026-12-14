from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlmodel import delete

from app.api.waiver.evidence import verify_void
from app.api.waiver.models import WaiverSignatureParticipant, WaiverTemplateVersion
from app.core.config import settings
from tests.api import test_waivers as waiver_fixtures
from tests.api.test_waivers import (
    BASE,
    _attendee,
    _auth,
    _create_and_publish,
    _draft,
    _human,
    _human_auth,
    _kiosk_handoff,
    _kiosk_session,
    _my_waiver,
    _participant,
    _product,
    _publish,
    _roster,
    _sign,
    _signatures,
    _signing_body,
    _tenant_crud,
    _ticket,
)

signer = waiver_fixtures.signer
waiver_io = waiver_fixtures.waiver_io
waiver_security_events = waiver_fixtures.waiver_security_events


def _assert_unverifiable(response):
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "evidence_unverifiable"


@pytest.mark.usefixtures("waiver_io")
def test_draft_and_publication_writes_are_service_only(
    client, db, signer, admin_token_tenant_a, monkeypatch
):
    popup, human, attendee, _ = signer
    portal = _human_auth(human)
    admin = _auth(admin_token_tenant_a)
    first = _create_and_publish(client, popup, admin)
    stored = db.get(WaiverTemplateVersion, UUID(first["id"]))
    assert (
        _sign(
            client, popup, portal, _signing_body(first, _participant(attendee))
        ).status_code
        == 201
    )
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        _tenant_crud(db, popup.tenant_id) as scoped,
    ):
        scoped.execute(
            text("""
                INSERT INTO waiver_template_versions (
                    id, tenant_id, popup_id, template_id, version_number, content,
                    content_sha256, published_by, published_at, requires_resign,
                    publication_key_id, publication_hmac
                )
                SELECT :id, tenant_id, popup_id, template_id, 2, content,
                       content_sha256, published_by, now(), true, publication_key_id,
                       publication_hmac
                FROM waiver_template_versions WHERE id = :first
            """),
            {"id": uuid4(), "first": stored.id},
        )
    assert _roster(client, popup, admin, status="signed")["total"] == 1
    assert _my_waiver(client, popup, portal)["version"]["id"] == first["id"]
    with (
        pytest.raises(ProgrammingError, match="permission denied"),
        _tenant_crud(db, popup.tenant_id) as scoped,
    ):
        scoped.execute(
            text("UPDATE waiver_templates SET draft_content = 'null' WHERE id = :id"),
            {"id": stored.template_id},
        )

    assert client.put(
        f"{BASE}/{popup.id}/template",
        headers=admin,
        json=_draft(title="Synthetic authorized revision"),
    ).is_success
    original_keys = settings.WAIVER_HMAC_KEYS
    monkeypatch.setattr(
        settings, "WAIVER_HMAC_KEYS", original_keys | {"new-key": SecretStr("N" * 32)}
    )
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "new-key")
    second = _publish(client, popup, admin, requires_resign=True)
    assert second["version_number"] == 2
    assert _roster(client, popup, admin, status="outdated")["total"] == 1
    history = client.get(
        f"{BASE}/{popup.id}/attendees/{attendee.id}/signatures", headers=admin
    )
    assert history.is_success
    assert [row["evidence_state"] for row in history.json()] == ["superseded"]
    published = client.get(f"{BASE}/{popup.id}/template/versions", headers=admin).json()
    assert [row["id"] for row in published] == [second["id"], first["id"]]
    assert _my_waiver(client, popup, portal)["version"]["id"] == second["id"]
    template = client.get(f"{BASE}/{popup.id}/template", headers=admin).json()
    assert template["current_published_version_id"] == second["id"]

    # The newest unverified row is neither legal terms nor an authority on
    # whether an attendee can use the most recent verifiable publication.
    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", original_keys)
    status = _my_waiver(client, popup, portal)
    assert status["version"]["id"] == first["id"]
    assert status["attendees"][0]["status"] == "unverifiable"


def test_unknown_cutoff_blocks_all_collection_and_leaves_verified_terms_readable(
    client, db, signer, tenant_a, admin_token_tenant_a, waiver_io, monkeypatch
):
    popup, human, attendee, ticket = signer
    admin = _auth(admin_token_tenant_a)
    path = f"{BASE}/{popup.id}"
    other_human = _human(db, tenant_a)
    other = _attendee(db, popup, human_id=other_human.id, email=other_human.email)
    _ticket(db, _product(db, popup), other)
    db.commit()
    _create_and_publish(client, popup, admin)

    keys = settings.WAIVER_HMAC_KEYS | {"cutoff-key": SecretStr("R" * 32)}
    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", keys)
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "cutoff-key")
    assert client.put(
        f"{path}/template", headers=admin, json=_draft(title="Required re-sign")
    ).is_success
    _publish(client, popup, admin, requires_resign=True)
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "test-key")
    assert client.put(
        f"{path}/template", headers=admin, json=_draft(title="Keep signatures")
    ).is_success
    version = _publish(client, popup, admin)
    signed_body = _signing_body(version, _participant(other))
    signed_portal = _human_auth(other_human)
    assert _sign(client, popup, signed_portal, signed_body).status_code == 201
    assert _roster(client, popup, admin, status="missing")["total"] == 1
    kiosk = _kiosk_session(client, popup, admin)
    grant = _kiosk_handoff(
        client, popup, _kiosk_session(client, popup, admin), attendee, version
    )
    portal = _human_auth(human)
    body = _signing_body(version, _participant(attendee))
    reminder = f"{path}/attendees/{attendee.id}/remind"

    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", {"test-key": keys["test-key"]})
    status = _my_waiver(client, popup, portal)
    assert status["version"]["id"] == version["id"]
    assert status["attendees"][0]["status"] == "unverifiable"
    assert _roster(client, popup, admin, status="missing")["total"] == 0
    assert _roster(client, popup, admin, status="unverifiable")["total"] == 2
    scan = client.post(
        f"/api/v1/attendees/check-in/{ticket.check_in_code}",
        params={"popup_id": str(popup.id)},
        headers=admin,
        json={"source": "qr"},
    )
    assert scan.is_success and scan.json()["waiver_status"] == "unverifiable"
    _assert_unverifiable(_sign(client, popup, portal, body))
    _assert_unverifiable(_sign(client, popup, signed_portal, signed_body))
    _assert_unverifiable(
        client.post(
            f"{path}/kiosk/handoff",
            headers=kiosk,
            json={k: body[k] for k in ("version_id", "content_sha256")}
            | {"attendee_id": str(attendee.id)},
        )
    )
    _assert_unverifiable(client.get(f"{path}/kiosk/handoff", headers=grant))
    _assert_unverifiable(
        client.post(f"{path}/kiosk/{attendee.id}/sign", headers=grant, json=body)
    )
    _assert_unverifiable(client.post(reminder, headers=admin))
    assert (
        len(_signatures(db, popup))
        == waiver_io[0].uploads
        == waiver_io[1].await_count
        == 1
    )

    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", keys)
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "missing"
    assert client.get(f"{path}/kiosk/handoff", headers=grant).is_success
    assert client.post(reminder, headers=admin).json()["result"] == "sent"
    assert (
        client.post(
            f"{path}/kiosk/{attendee.id}/sign", headers=grant, json=body
        ).status_code
        == 201
    )


@pytest.mark.usefixtures("waiver_io")
@pytest.mark.parametrize("damage", ["array", "row"])
def test_damaged_membership_quarantines_all_affected_attendees_and_surfaces_history(
    client, db, signer, admin_token_tenant_a, damage
):
    popup, human, attendee, _ = signer
    admin = _auth(admin_token_tenant_a)
    portal = _human_auth(human)
    path = f"{BASE}/{popup.id}"
    other = _attendee(db, popup, "Synthetic unrelated attendee")
    db.commit()
    version = _create_and_publish(client, popup, admin)
    body = _signing_body(version, _participant(attendee))
    assert _sign(client, popup, portal, body).status_code == 201
    (record,) = _signatures(db, popup)
    execution_id = record.id
    assert _roster(client, popup, admin, status="signed")["total"] == 1
    affected = {attendee.id}
    if damage == "array":
        record.sealed_attendee_ids = [other.id]
        db.add(record)
        affected.add(other.id)
    else:
        db.exec(
            delete(WaiverSignatureParticipant).where(
                WaiverSignatureParticipant.signature_id == execution_id
            )
        )
    db.commit()

    roster = _roster(client, popup, admin, status="unverifiable")
    assert {UUID(row["attendee_id"]) for row in roster["results"]} == affected
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "unverifiable"
    for attendee_id in affected:
        history = client.get(
            f"{path}/attendees/{attendee_id}/signatures", headers=admin
        )
        assert history.is_success
        (row,) = history.json()
        assert (row["id"], row["evidence_state"]) == (str(execution_id), "unverifiable")
    _assert_unverifiable(
        _sign(
            client,
            popup,
            portal,
            body | {"signature": {"kind": "typed", "data": "Different mark"}},
        )
    )
    assert client.post(
        f"{path}/signatures/{execution_id}/void",
        headers=admin,
        json={"reason": "Damaged evidence"},
    ).is_success
    assert _roster(client, popup, admin, status="unverifiable")["total"] == 0
    assert _sign(client, popup, portal, body).status_code == 201


def test_malformed_audit_rows_do_not_break_roster_or_clear_enforcement(
    client, db, signer, admin_token_tenant_a, waiver_io
):
    popup, human, attendee, _ = signer
    admin = _auth(admin_token_tenant_a)
    path = f"{BASE}/{popup.id}"
    version = _create_and_publish(client, popup, admin)
    reminder = f"{path}/attendees/{attendee.id}/remind"
    assert client.post(reminder, headers=admin).json()["result"] == "sent"
    with _tenant_crud(db, popup.tenant_id) as scoped:
        scoped.execute(
            text("""
                INSERT INTO waiver_audit_events (
                    id, tenant_id, popup_id, entity_type, entity_id, event,
                    created_at, event_metadata, actor_human_id
                ) VALUES (
                    :id, :tenant, :popup, 'attendee', :attendee, 'reminder_sent',
                    'infinity', '[]', :human
                )
            """),
            {
                "id": uuid4(),
                "tenant": popup.tenant_id,
                "popup": popup.id,
                "attendee": attendee.id,
                "human": human.id,
            },
        )
    row = _roster(client, popup, admin)["results"][0]
    assert (
        datetime.fromisoformat(row["last_reminded_at"]).date()
        == datetime.now(UTC).date()
    )
    assert row["status"] == "missing"
    assert client.post(reminder, headers=admin).json()["result"] == "recently_sent"
    assert waiver_io[1].await_count == 1
    portal = _human_auth(human)
    body = _signing_body(version, _participant(attendee))
    assert _sign(client, popup, portal, body).status_code == 201
    assert (
        _sign(
            client,
            popup,
            portal,
            body | {"signature": {"kind": "typed", "data": "Different mark"}},
        ).json()["detail"]["code"]
        == "already_signed"
    )


@pytest.mark.usefixtures("waiver_io")
def test_unsealed_void_cannot_remove_clearance_or_prevent_admin_void(
    client, db, signer, admin_token_tenant_a, waiver_security_events
):
    popup, human, attendee, _ = signer
    admin = _auth(admin_token_tenant_a)
    portal = _human_auth(human)
    version = _create_and_publish(client, popup, admin)
    body = _signing_body(version, _participant(attendee))
    first = _sign(client, popup, portal, body)
    assert first.status_code == 201
    execution_id = UUID(first.json()["id"])
    with pytest.raises(ProgrammingError), _tenant_crud(db, popup.tenant_id) as scoped:
        scoped.execute(
            text(
                "UPDATE waiver_signatures SET voided_at = now(), void_reason = 'Unsealed' WHERE id = :id"
            ),
            {"id": execution_id},
        )
    db.execute(
        text(
            "UPDATE waiver_signatures SET voided_at = now(), void_reason = 'Unsealed' WHERE id = :id"
        ),
        {"id": execution_id},
    )
    db.commit()
    assert _roster(client, popup, admin, status="signed")["total"] == 1
    assert _sign(client, popup, portal, body).json() == first.json()
    assert waiver_security_events == [
        {
            "waiver_event": "unsealed_void_ignored",
            "waiver_entity_id": str(execution_id),
        }
    ]
    void_url = f"{BASE}/{popup.id}/signatures/{execution_id}/void"
    assert client.post(
        void_url, headers=admin, json={"reason": "Reviewed and corrected"}
    ).is_success
    assert verify_void(_signatures(db, popup)[0])
    with pytest.raises(IntegrityError), db.get_bind().begin() as connection:
        connection.execute(
            text("UPDATE waiver_signatures SET voided_at = NULL WHERE id = :id"),
            {"id": execution_id},
        )
    with pytest.raises(ProgrammingError), _tenant_crud(db, popup.tenant_id) as scoped:
        scoped.execute(
            text("UPDATE waiver_signatures SET void_hmac = NULL WHERE id = :id"),
            {"id": execution_id},
        )
    assert _roster(client, popup, admin, status="missing")["total"] == 1
    replacement = _sign(client, popup, portal, body)
    assert (
        replacement.status_code == 201
        and replacement.json()["id"] != first.json()["id"]
    )


def test_mixed_native_keys_fail_closed_and_restore_then_admin_void_resolves_corruption(
    client, db, signer, admin_token_tenant_a, waiver_io, monkeypatch
):
    popup, human, attendee, ticket = signer
    admin = _auth(admin_token_tenant_a)
    portal = _human_auth(human)
    version = _create_and_publish(client, popup, admin)
    bucket, mail = waiver_io
    keys = settings.WAIVER_HMAC_KEYS | {
        "execution": SecretStr("E" * 32),
        "current": SecretStr("C" * 32),
    }
    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", keys)
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "execution")
    body = _signing_body(version, _participant(attendee))
    result = _sign(client, popup, portal, body)
    assert result.status_code == 201 and result.json()["pdf_ready"]
    execution_id = UUID(result.json()["id"])
    history_url = f"{BASE}/{popup.id}/attendees/{attendee.id}/signatures"
    detail_url = f"{BASE}/{popup.id}/signatures/{execution_id}"

    def assert_state(expected):
        history = client.get(history_url, headers=admin)
        assert history.is_success
        (entry,) = history.json()
        assert entry["id"] == str(execution_id)
        assert entry["evidence_state"] == expected
        detail = client.get(detail_url, headers=admin)
        assert detail.is_success
        assert detail.json()["evidence_state"] == expected

    assert_state("valid")
    (record,) = _signatures(db, popup)
    assert record.hmac_key_id == "execution"
    assert (
        db.get(WaiverTemplateVersion, UUID(version["id"])).publication_key_id
        == "test-key"
    )
    pdf_url = f"{BASE}/my/signatures/{execution_id}/pdf"
    assert client.get(pdf_url, headers=portal).is_success

    kiosk = _kiosk_session(client, popup, admin)
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "current")
    monkeypatch.setattr(
        settings,
        "WAIVER_HMAC_KEYS",
        {k: v for k, v in keys.items() if k != "execution"},
    )
    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "unverifiable"
    assert_state("unverifiable")
    for submitted in (
        body,
        body | {"signature": {"kind": "typed", "data": "Other mark"}},
    ):
        _assert_unverifiable(_sign(client, popup, portal, submitted))
    assert (
        client.post(
            f"{BASE}/{popup.id}/kiosk/attendees",
            headers=kiosk,
            json={"search": attendee.name},
        ).json()
        == []
    )
    _assert_unverifiable(
        client.post(
            f"{BASE}/{popup.id}/kiosk/handoff",
            headers=kiosk,
            json={
                "attendee_id": str(attendee.id),
                "version_id": version["id"],
                "content_sha256": version["content_sha256"],
            },
        )
    )
    door = client.post(
        f"{BASE}/{popup.id}/door", headers=kiosk, json={"code": ticket.check_in_code}
    )
    assert (
        door.is_success
        and door.json()["status"] == "unverifiable"
        and door.json()["staff_review_required"]
    )
    scan = client.post(
        f"/api/v1/attendees/check-in/{ticket.check_in_code}",
        params={"popup_id": str(popup.id)},
        headers=admin,
        json={"source": "qr"},
    )
    assert scan.is_success and scan.json()["waiver_status"] == "unverifiable"
    assert (
        client.post(
            f"{BASE}/{popup.id}/attendees/{attendee.id}/remind", headers=admin
        ).json()["result"]
        == "not_required"
    )
    assert len(_signatures(db, popup)) == bucket.uploads == mail.await_count == 1
    assert client.get(pdf_url, headers=portal).status_code == 503

    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", keys)
    assert _roster(client, popup, admin, status="signed")["total"] == 1
    assert_state("valid")
    assert client.get(pdf_url, headers=portal).is_success
    assert client.put(
        f"{BASE}/{popup.id}/template",
        headers=admin,
        json=_draft(title="Synthetic new publication key"),
    ).is_success
    new_version = _publish(client, popup, admin)
    monkeypatch.setattr(
        settings, "WAIVER_HMAC_KEYS", {k: v for k, v in keys.items() if k != "test-key"}
    )
    assert _my_waiver(client, popup, portal)["version"]["id"] == new_version["id"]
    assert _roster(client, popup, admin, status="unverifiable")["total"] == 1
    assert_state("unverifiable")

    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", keys)
    assert _roster(client, popup, admin, status="signed")["total"] == 1
    # A warm result is not evidence when a key's bytes change under the same ID.
    monkeypatch.setattr(
        settings, "WAIVER_HMAC_KEYS", keys | {"execution": SecretStr("X" * 32)}
    )
    assert _roster(client, popup, admin, status="signed")["total"] == 0
    assert _roster(client, popup, admin, status="unverifiable")["total"] == 1
    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", keys)
    assert _roster(client, popup, admin, status="signed")["total"] == 1
    # A raw mark change cannot hide behind its old signed digest.
    db.execute(
        text(
            "UPDATE waiver_signatures SET signature_data = 'Damaged mark' WHERE id = :id"
        ),
        {"id": execution_id},
    )
    db.commit()
    assert _roster(client, popup, admin, status="unverifiable")["total"] == 1
    assert_state("unverifiable")
    new_body = _signing_body(new_version, _participant(attendee))
    _assert_unverifiable(_sign(client, popup, portal, new_body))
    void = client.post(
        f"{BASE}/{popup.id}/signatures/{execution_id}/void",
        headers=admin,
        json={"reason": "Corrupted evidence reviewed"},
    )
    assert void.is_success and verify_void(_signatures(db, popup)[0])
    assert_state("voided")
    assert _roster(client, popup, admin, status="missing")["total"] == 1
    assert _sign(client, popup, portal, new_body).status_code == 201
