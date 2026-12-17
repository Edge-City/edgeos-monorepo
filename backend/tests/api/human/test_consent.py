import csv
import io
import uuid
from datetime import datetime

import pytest
from sqlalchemy import text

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
    return auth(create_access_token(subject=person.id, token_type="human"))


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


def test_profile_cannot_write_consent(client, headers):
    fields = {
        "terms_accepted_version": "v1",
        "terms_accepted_at": "2026-01-01T00:00:00Z",
        "updates_opt_in": "yes",
        "updates_opt_in_at": "2026-01-01T00:00:00Z",
        "updates_opt_in_source": "spoofed",
    }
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


def test_export_forbidden(
    client, headers, operator_token_tenant_a, viewer_token_tenant_a
):
    for caller in (headers, auth(operator_token_tenant_a), auth(viewer_token_tenant_a)):
        assert client.get(EXPORT, headers=caller).status_code == 403
