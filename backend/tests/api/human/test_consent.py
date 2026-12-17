import csv
import io
import uuid
from datetime import datetime
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text

from app.api.access.introspection import SCOPE_ROUTES_REGISTRY
from app.api.application.models import Applications
from app.api.group.models import GroupLeaders, GroupMembers, Groups
from app.api.human.models import Humans
from app.api.human.schemas import (
    HumanCreate,
    HumanProfileUpdate,
    HumanUpdate,
    UpdatesOptIn,
)
from app.core.security import create_access_token
from app.main import application
from app.services.subscriber_lookup import get_subscriber_lookup
from tests._flow_helpers import application_flow_id, group_flow_id

ME = "/api/v1/humans/me"
EXPORT = "/api/v1/humans/updates-opt-in/export"
URL = "https://example.com/terms"


def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def person(db, tenant_a):
    previous = tenant_a.consent_terms_version, tenant_a.consent_terms_url
    tenant_a.consent_terms_version = "v1"
    tenant_a.consent_terms_url = URL
    human = Humans(
        tenant_id=tenant_a.id,
        email=f"consent-{uuid.uuid4().hex}@example.com",
        first_name="=1+1",
    )
    db.add(human)
    db.commit()
    yield human
    db.rollback()
    tenant_a.consent_terms_version, tenant_a.consent_terms_url = previous
    db.delete(human)
    db.commit()


@pytest.fixture
def headers(person):
    return auth(
        create_access_token(
            subject=person.id, token_type="human", verified_email=person.email
        )
    )


def submit(client, headers, choice, version="v1"):
    return client.post(
        f"{ME}/consent",
        headers=headers,
        json={"terms_version": version, "updates_opt_in": choice},
    )


def test_first_login_and_idempotent_acceptance(client, headers):
    consent = client.get(ME, headers=headers).json()["consent"]
    assert consent == {
        "terms_version": "v1",
        "terms_url": URL,
        "terms_accepted_version": None,
        "terms_accepted_at": None,
        "updates_opt_in": "not_asked",
        "updates_opt_in_at": None,
        "updates_opt_in_source": None,
        "needs_terms": True,
        "ask_updates": True,
    }
    accepted = submit(client, headers, True).json()
    assert accepted["terms_accepted_version"] == "v1"
    assert accepted["updates_opt_in"] == "yes"
    assert accepted["updates_opt_in_source"] == "portal_terms_prompt"
    assert not accepted["needs_terms"] and not accepted["ask_updates"]
    assert accepted["updates_opt_in_at"] == accepted["terms_accepted_at"]
    assert datetime.fromisoformat(accepted["terms_accepted_at"]).tzinfo is not None
    assert submit(client, headers, True).json() == accepted
    assert client.get(ME, headers=headers).json()["consent"] == accepted
    changed = submit(client, headers, False).json()
    assert changed["updates_opt_in"] == "no"
    assert changed["terms_accepted_at"] == accepted["terms_accepted_at"]


def test_decline_survives_new_terms(client, headers, tenant_a, admin_token_tenant_a):
    declined = submit(client, headers, False).json()
    assert declined["updates_opt_in"] == "no"
    assert not declined["ask_updates"]
    path = f"/api/v1/tenants/{tenant_a.id}"
    admin = auth(admin_token_tenant_a)
    invalid = client.patch(
        path, headers=admin, json={"consent_terms_url": "http://example.com"}
    )
    assert invalid.status_code == 422
    result = client.patch(path, headers=admin, json={"consent_terms_version": "v2"})
    assert result.json()["consent_terms_version"] == "v2"
    current = client.get(ME, headers=headers).json()["consent"]
    assert current["needs_terms"] and not current["ask_updates"]
    stale = submit(client, headers, True)
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "terms_version_stale"
    updated = submit(client, headers, None, "v2").json()
    assert updated["terms_accepted_version"] == "v2"
    assert updated["updates_opt_in"] == "no"
    assert updated["updates_opt_in_at"] == declined["updates_opt_in_at"]
    assert not updated["ask_updates"] and not updated["needs_terms"]


def test_prompt_off(client, db, tenant_a, headers):
    tenant_a.consent_terms_version = None
    db.commit()
    assert not client.get(ME, headers=headers).json()["consent"]["needs_terms"]
    result = submit(client, headers, True)
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "terms_not_configured"


def test_subscribed_and_null_choice(client, db, person, headers, monkeypatch):
    db.execute(
        text("UPDATE humans SET updates_opt_in = NULL WHERE id = :id"), {"id": person.id}
    )
    db.commit()
    assert client.get(ME, headers=headers).json()["consent"]["ask_updates"]
    identity = person.tenant_id, person.email

    class Subscribed:
        def is_subscribed(self, tenant_id, email):
            return (tenant_id, email) == identity

    monkeypatch.setitem(
        application.dependency_overrides, get_subscriber_lookup, Subscribed
    )
    assert not client.get(ME, headers=headers).json()["consent"]["ask_updates"]
    result = submit(client, headers, None).json()
    assert result["updates_opt_in"] == "not_asked"
    assert result["updates_opt_in_at"] is None
    assert not result["ask_updates"]


def test_legacy_session_can_accept_terms_but_not_choose_updates(client, person):
    legacy = auth(create_access_token(subject=person.id, token_type="human"))
    for choice in (True, False):
        response = submit(client, legacy, choice)
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "reauth_required"
    assert client.get(ME, headers=legacy).json()["consent"]["needs_terms"]
    accepted = submit(client, legacy, None).json()
    assert not accepted["needs_terms"]
    assert accepted["updates_opt_in"] == "not_asked"


def test_deleted_tenant_cannot_accept(client, db, tenant_a, person, headers):
    tenant_a.deleted = True
    db.commit()
    try:
        response = submit(client, headers, True)
        assert response.status_code == 404
        assert response.json()["detail"] == "This organization is no longer available"
        db.refresh(person)
        assert person.terms_accepted_version is None
        assert person.updates_opt_in == UpdatesOptIn.NOT_ASKED
    finally:
        tenant_a.deleted = False
        db.commit()


def test_only_explicit_portal_choices(client, person, headers):
    partner = create_access_token(
        subject=person.id,
        token_type="human",
        issued_via="third_party",
        scopes=["portal:profile:write"],
    )
    assert submit(client, auth(partner), True).status_code == 403
    assert submit(client, headers, "yes").status_code == 422
    consent = client.get(ME, headers=headers).json()["consent"]
    assert consent["needs_terms"] and consent["ask_updates"]


def test_partner_discovery_omits_consent():
    routes = SCOPE_ROUTES_REGISTRY["portal:profile:write"]
    assert any(route.path == ME for route in routes)
    assert all(route.path != f"{ME}/consent" for route in routes)


@pytest.mark.parametrize(
    "url",
    [
        "https:example.com",
        "https:///terms",
        "/terms",
        "javascript:alert(1)",
        "data:,x",
        pytest.param("https://example.com/" + "é" * 400, id="encoded-too-long"),
    ],
)
def test_invalid_terms_url(client, tenant_a, admin_token_tenant_a, url):
    result = client.patch(
        f"/api/v1/tenants/{tenant_a.id}",
        headers=auth(admin_token_tenant_a),
        json={"consent_terms_url": url},
    )
    assert result.status_code == 422


def test_terms_url_is_canonical(client, headers, tenant_a, admin_token_tenant_a):
    result = client.patch(
        f"/api/v1/tenants/{tenant_a.id}",
        headers=auth(admin_token_tenant_a),
        json={"consent_terms_url": "HTTPS://EXAMPLE.COM:443/new terms"},
    )
    assert result.status_code == 200
    consent = client.get(ME, headers=headers).json()["consent"]
    assert consent["terms_url"] == "https://example.com/new%20terms"


def test_forged_identity_ignored(client, db, person, headers, tenant_b):
    other = Humans(tenant_id=tenant_b.id, email=f"{uuid.uuid4().hex}@example.com")
    db.add(other)
    db.commit()
    try:
        response = client.post(
            f"{ME}/consent",
            headers={**headers, "X-Tenant-Id": str(tenant_b.id)},
            json={
                "human_id": str(other.id),
                "tenant_id": str(tenant_b.id),
                "terms_version": "v1",
                "updates_opt_in": True,
                "updates_opt_in_email": other.email,
            },
        )
        assert response.status_code == 200
        db.refresh(other)
        db.refresh(person)
        assert other.terms_accepted_version is None
        assert other.updates_opt_in == UpdatesOptIn.NOT_ASKED
        assert person.updates_opt_in_email == person.email
        assert person.updates_opt_in == UpdatesOptIn.YES
    finally:
        db.delete(other)
        db.commit()


@pytest.fixture
def fields():
    return {
        "terms_accepted_version": "v1",
        "terms_accepted_at": "2026-01-01T00:00:00Z",
        "updates_opt_in": "yes",
        "updates_opt_in_at": "2026-01-01T00:00:00Z",
        "updates_opt_in_source": "spoofed",
        "updates_opt_in_email": "spoofed@example.com",
    }


def test_staff_cannot_write_consent(
    client, db, fields, person, superadmin_token, admin_token_tenant_a
):
    response = client.patch(
        f"/api/v1/humans/{person.id}",
        headers=auth(admin_token_tenant_a),
        json={**fields, "first_name": "Updated"},
    )
    assert response.status_code == 200
    db.refresh(person)
    assert person.first_name == "Updated"
    response = client.post(
        "/api/v1/humans",
        headers={**auth(superadmin_token), "X-Tenant-Id": str(person.tenant_id)},
        json={**fields, "email": f"{uuid.uuid4().hex}@example.com"},
    )
    assert response.status_code == 201
    created = db.get_one(Humans, uuid.UUID(response.json()["id"]))
    try:
        for human in (person, created):
            assert human.updates_opt_in == UpdatesOptIn.NOT_ASKED
            assert all(
                getattr(human, key) is None for key in fields if key != "updates_opt_in"
            )
    finally:
        db.delete(created)
        db.commit()


def test_profile_cannot_write_consent(client, headers, fields):
    for schema in (HumanCreate, HumanProfileUpdate, HumanUpdate):
        assert fields.keys().isdisjoint(schema.model_fields)
    before = client.get(ME, headers=headers).json()["consent"]
    response = client.patch(ME, headers=headers, json={**fields, "first_name": "Test"})
    assert response.status_code in (200, 422)
    assert client.get(ME, headers=headers).json()["consent"] == before


def test_export(client, db, person, headers, tenant_b, admin_token_tenant_a):
    accepted = submit(client, headers, True).json()
    others = [
        Humans(
            tenant_id=tenant,
            email=f"{uuid.uuid4().hex}@example.com",
            updates_opt_in=choice,
        )
        for tenant, choice in (
            (tenant_b.id, UpdatesOptIn.YES),
            (person.tenant_id, UpdatesOptIn.NO),
            (person.tenant_id, UpdatesOptIn.NOT_ASKED),
        )
    ]
    for other in others:
        other.updates_opt_in_email = other.email
    db.add_all(others)
    db.commit()
    try:
        response = client.get(EXPORT, headers=auth(admin_token_tenant_a))
        assert response.headers["content-type"].startswith("text/csv")
        rows = list(csv.reader(io.StringIO(response.text)))
        assert rows == [
            [
                "email",
                "first_name",
                "last_name",
                "updates_opt_in_at",
                "updates_opt_in_source",
                "terms_accepted_version",
                "terms_accepted_at",
            ],
            [
                person.email,
                "'=1+1",
                "",
                datetime.fromisoformat(accepted["updates_opt_in_at"]).isoformat(),
                "portal_terms_prompt",
                "v1",
                datetime.fromisoformat(accepted["terms_accepted_at"]).isoformat(),
            ],
        ]
    finally:
        for other in others:
            db.delete(other)
        db.commit()


def test_group_leader_email_change_does_not_transfer_consent(
    client, db, person, headers, popup_tenant_a, admin_token_tenant_a, monkeypatch
):
    tenant_id = person.tenant_id
    popup_id = popup_tenant_a.id
    leader = Humans(tenant_id=tenant_id, email=f"{uuid.uuid4().hex}@example.com")
    group = Groups(
        tenant_id=tenant_id,
        popup_id=popup_id,
        sales_flow_id=group_flow_id(db, popup_id),
        name="Consent",
        slug=f"consent-{uuid.uuid4().hex}",
    )
    member_app = Applications(
        tenant_id=tenant_id,
        popup_id=popup_id,
        human_id=person.id,
        sales_flow_id=application_flow_id(db, popup_id),
        status="draft",
    )
    db.add_all([group, leader, member_app])
    db.flush()
    membership = GroupMembers(
        group_id=group.id, human_id=person.id, tenant_id=tenant_id
    )
    leadership = GroupLeaders(
        group_id=group.id, human_id=leader.id, tenant_id=tenant_id
    )
    db.add_all([membership, leadership])
    db.commit()
    admin = auth(admin_token_tenant_a)
    try:
        original = submit(client, headers, True).json()
        assert person.email in client.get(EXPORT, headers=admin).text
        mail = AsyncMock()
        monkeypatch.setattr("app.api.auth.crud.get_email_service", lambda: mail)
        monkeypatch.setattr("app.api.auth.crud.is_redis_available", lambda: False)
        login = client.post(
            "/api/v1/auth/human/login",
            json={"tenant_id": str(tenant_id), "email": person.email},
        )
        assert login.status_code == 200
        old_code = mail.send_login_code_human.call_args.kwargs["context"].auth_code

        replacement = f"New-{uuid.uuid4().hex}@example.com"
        token = create_access_token(subject=leader.id, token_type="human")
        changed = client.put(
            f"/api/v1/groups/my/{group.id}/members/{person.id}",
            headers=auth(token),
            json={"email": replacement},
        )
        assert changed.status_code == 200
        assert changed.json()["email"] == replacement.lower()
        assert not list(csv.DictReader(io.StringIO(client.get(EXPORT, headers=admin).text)))
        current = client.get(ME, headers=headers).json()["consent"]
        assert current["ask_updates"] and not current["needs_terms"]
        assert current["updates_opt_in"] == "not_asked"
        assert current["updates_opt_in_source"] is None
        assert current["updates_opt_in_at"] is None
        rejected = submit(client, headers, True)
        assert rejected.status_code == 409
        assert rejected.json()["detail"]["code"] == "reauth_required"
        assert client.get(ME, headers=headers).json()["consent"] == current

        credentials = {"tenant_id": str(tenant_id), "email": replacement.upper()}
        replay = client.post(
            "/api/v1/auth/human/authenticate", json={**credentials, "code": old_code}
        )
        assert replay.status_code == 400
        assert replay.json()["detail"] == "No authentication code pending"

        login = client.post("/api/v1/auth/human/login", json=credentials)
        assert login.status_code == 200
        code = mail.send_login_code_human.call_args.kwargs["context"].auth_code
        authenticated = client.post(
            "/api/v1/auth/human/authenticate", json={**credentials, "code": code}
        )
        assert authenticated.status_code == 200
        fresh = auth(authenticated.json()["access_token"])
        renewed = submit(client, fresh, True).json()
        assert renewed["updates_opt_in_at"] != original["updates_opt_in_at"]
        assert replacement.lower() in client.get(EXPORT, headers=admin).text
    finally:
        for row in (membership, leadership, member_app):
            db.delete(row)
        db.flush()
        db.delete(group)
        db.delete(leader)
        db.commit()


def test_export_forbidden(
    client,
    headers,
    tenant_a,
    operator_token_tenant_a,
    viewer_token_tenant_a,
    check_in_controller_token_tenant_a,
    superadmin_token,
    admin_api_key_factory,
):
    _, key = admin_api_key_factory(["humans:read", "humans:write"])
    for caller in (
        headers,
        auth(operator_token_tenant_a),
        auth(viewer_token_tenant_a),
        auth(check_in_controller_token_tenant_a),
        {**auth(superadmin_token), "X-Tenant-Id": str(tenant_a.id)},
        auth(key),
    ):
        assert client.get(EXPORT, headers=caller).status_code == 403
