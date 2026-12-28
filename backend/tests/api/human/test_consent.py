import csv
import io
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import delete

from app.api.access.introspection import SCOPE_ROUTES_REGISTRY
from app.api.application.models import Applications
from app.api.group.models import GroupLeaders, GroupMembers, Groups
from app.api.human.models import Humans, NewsletterContact, NewsletterPrompt
from app.api.human.schemas import (
    HumanCreate,
    HumanProfileUpdate,
    HumanUpdate,
)
from app.core.security import create_access_token
from tests._flow_helpers import application_flow_id, group_flow_id

ME = "/api/v1/humans/me"
ADMIN = "/api/v1/humans/newsletter"
EXPORT = ADMIN + "/queue.csv"
URL = "https://example.com/terms"


def auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def person(db, tenant_a, monkeypatch):
    monkeypatch.setattr(
        "app.core.config.settings.NEWSLETTER_TEST_EMAIL_DOMAIN", "example.com"
    )
    settings = (
        "consent_terms_version",
        "consent_terms_url",
        "consent_privacy_url",
        "newsletter_url",
        "newsletter_list_updated_at",
        "newsletter_opt_outs_updated_at",
    )
    previous = {key: getattr(tenant_a, key) for key in settings}
    tenant_a.consent_privacy_url = "https://example.com/privacy"
    tenant_a.newsletter_url = "https://example.com/news"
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
    db.refresh(tenant_a)
    for key, value in previous.items():
        setattr(tenant_a, key, value)
    for table in (NewsletterContact, NewsletterPrompt):
        db.execute(delete(table).where(table.tenant_id == tenant_a.id))
    db.delete(human)
    db.commit()


@pytest.fixture
def headers(person):
    return auth(
        create_access_token(
            subject=person.id, token_type="human", verified_email=person.email
        )
    )


@pytest.fixture
def admin(admin_token_tenant_a):
    return auth(admin_token_tenant_a)


def submit(client, headers, version="v1"):
    return client.post(
        f"{ME}/consent", headers=headers, json={"terms_version": version}
    )


def action(client, headers, value):
    return client.post(f"{ME}/newsletter", headers=headers, json={"action": value})


def upload(client, admin, kind, *emails):
    data = "\ufeffName,EMAIL\r\n" + "".join(f"Test,{email}\r\n" for email in emails)
    response = client.post(
        f"{ADMIN}/{kind}", headers=admin, files={"file": ("data.csv", data)}
    )
    assert response.status_code == 200, response.text
    return response.json()


def prompt(client, headers):
    return client.get(ME, headers=headers).json()["newsletter"]


SKIP = {"ask": False, "email": None}


def test_first_login_and_idempotent_acceptance(client, headers):
    assert client.get(ME, headers=headers).json()["consent"] == {
        "terms_version": "v1",
        "terms_url": URL,
        "privacy_url": "https://example.com/privacy",
        "terms_accepted_version": None,
        "terms_accepted_at": None,
        "needs_terms": True,
    }
    accepted = submit(client, headers).json()
    assert accepted["terms_accepted_version"] == "v1"
    assert not accepted["needs_terms"]
    assert datetime.fromisoformat(accepted["terms_accepted_at"]).tzinfo is not None
    assert submit(client, headers).json() == accepted
    assert client.get(ME, headers=headers).json()["consent"] == accepted


@pytest.mark.parametrize("kind", ["subscribers", "opt-outs"])
def test_both_lists_required(client, db, tenant_a, person, headers, admin, kind):
    assert submit(client, headers).status_code == 200
    assert prompt(client, headers) == SKIP
    other = "other@example.com"
    assert not upload(client, admin, kind, other)["ready"]
    assert prompt(client, headers) == SKIP
    remaining = "subscribers" if kind == "opt-outs" else "opt-outs"
    assert upload(client, admin, remaining, "second@example.com")["ready"]
    assert prompt(client, headers) == {"ask": True, "email": person.email}
    db.refresh(tenant_a)
    tenant_a.newsletter_url = None
    db.commit()
    assert prompt(client, headers) == SKIP
    tenant_a.newsletter_url = "https://example.com/news"
    tenant_a.newsletter_list_updated_at = datetime.now(UTC) - timedelta(days=15)
    db.commit()
    assert not client.get(ADMIN, headers=admin).json()["ready"]
    assert prompt(client, headers) == SKIP


@pytest.mark.parametrize(
    ("domain", "ask"),
    [
        (None, False),
        ("", False),
        ("com", False),
        ("sub.example.com", False),
        ("EXAMPLE.COM", True),
    ],
)
def test_staging_domain(client, headers, admin, monkeypatch, domain, ask):
    monkeypatch.setattr("app.core.config.settings.NEWSLETTER_TEST_EMAIL_DOMAIN", domain)
    upload(client, admin, "subscribers", "other@example.com")
    upload(client, admin, "opt-outs")
    submit(client, headers)
    response = prompt(client, headers)
    assert response["ask"] is ask
    assert bool(response["email"]) is ask


def test_subscriber_history(client, headers, admin, person):
    upload(client, admin, "opt-outs")
    submit(client, headers)
    email = person.email
    status = upload(client, admin, "subscribers", email, email.upper())
    assert status["subscribers"] == 1 and status["opted_out"] == 0
    assert prompt(client, headers) == SKIP
    status = upload(client, admin, "subscribers", "other@example.com")
    assert status["opted_out"] == 1
    assert prompt(client, headers) == SKIP
    status = upload(client, admin, "subscribers", email, "other@example.com")
    assert status["subscribers"] == 2 and status["opted_out"] == 0
    assert prompt(client, headers) == SKIP
    upload(client, admin, "opt-outs", email)
    status = upload(client, admin, "opt-outs", "third@example.com")
    assert status["subscribers"] == 1 and status["opted_out"] == 2
    assert prompt(client, headers) == SKIP


@pytest.mark.parametrize("answer", [None, "no", "yes"])
def test_once_per_email(client, db, tenant_a, person, headers, admin, answer):
    upload(client, admin, "subscribers", "other@example.com")
    upload(client, admin, "opt-outs")
    assert prompt(client, headers) == SKIP
    submit(client, headers)
    email = person.email
    assert prompt(client, headers) == {"ask": True, "email": email}
    assert action(client, headers, "seen").status_code == 204
    assert prompt(client, headers) == SKIP
    row = db.get_one(NewsletterPrompt, (tenant_a.id, email))
    seen = row.seen_at
    assert row.answer is None and row.answered_at is None
    assert row.source == "portal_newsletter_popup"
    if answer:
        assert action(client, headers, answer).status_code == 204
        db.refresh(row)
        answered = row.answered_at
        assert answered >= seen
        assert (
            action(client, headers, "yes" if answer == "no" else "no").status_code
            == 204
        )
        assert action(client, headers, "seen").status_code == 204
        db.refresh(row)
        assert (row.answer, row.answered_at, row.seen_at) == (answer, answered, seen)
    db.refresh(tenant_a)
    tenant_a.consent_terms_version = "v2"
    db.commit()
    assert submit(client, headers).json()["detail"]["code"] == "terms_version_stale"
    assert submit(client, headers, "v2").status_code == 200
    assert prompt(client, headers) == SKIP
    person.email = "changed@example.com"
    db.commit()
    second = Humans(tenant_id=tenant_a.id, email=email)
    db.add(second)
    db.commit()
    try:
        new = auth(
            create_access_token(
                subject=second.id, token_type="human", verified_email=email
            )
        )
        assert submit(client, new, "v2").status_code == 200
        assert prompt(client, new) == SKIP
        queued = list(csv.reader(io.StringIO(client.get(EXPORT, headers=admin).text)))
        assert queued == ([["email"], [email]] if answer == "yes" else [["email"]])
    finally:
        db.delete(second)
        db.commit()


def test_queue_and_confirmation(
    client, db, headers, admin, person, admin_token_tenant_b
):
    email = person.email
    assert action(client, headers, "yes").status_code == 204
    assert client.get(ADMIN, headers=admin).json()["queued"] == 1
    other = auth(admin_token_tenant_b)
    assert email not in client.get(EXPORT, headers=other).text
    assert client.get(ADMIN, headers=other).json()["queued"] == 0
    status = upload(client, admin, "opt-outs", email)
    assert status["queued"] == 0 and email not in client.get(EXPORT, headers=admin).text
    status = upload(client, admin, "subscribers", email)
    assert status["queued"] == 0 and status["subscribers"] == 1
    assert client.get(ADMIN, headers=other).json()["subscribers"] == 0
    row = db.get_one(NewsletterPrompt, (person.tenant_id, email))
    assert row.subscribed_at == datetime.fromisoformat(status["list_updated_at"])


def test_queue_neutralizes_formula(client, db, admin, person):
    person.email = "+test@example.com"
    db.commit()
    caller = auth(
        create_access_token(
            subject=person.id, token_type="human", verified_email=person.email
        )
    )
    assert action(client, caller, "yes").status_code == 204
    assert client.get(EXPORT, headers=admin).text.splitlines() == [
        "email",
        "'+test@example.com",
    ]


def test_concurrent_actions_and_upload(client, db, headers, admin, person):
    email = person.email
    with ThreadPoolExecutor(max_workers=3) as executor:
        answers = [
            executor.submit(action, client, headers, value) for value in ("seen", "yes")
        ]
        uploaded = executor.submit(upload, client, admin, "subscribers", email)
        assert all(f.result().status_code == 204 for f in answers)
        assert uploaded.result()["subscribers"] == 1
    row = db.get_one(NewsletterPrompt, (person.tenant_id, email))
    assert row.answer == "yes" and row.subscribed_at is not None
    assert email not in client.get(EXPORT, headers=admin).text


@pytest.mark.parametrize("verified", [None, "wrong@example.com"])
def test_verified_email_required(client, admin, person, headers, verified):
    upload(client, admin, "subscribers", "other@example.com")
    upload(client, admin, "opt-outs")
    caller = auth(
        create_access_token(
            subject=person.id, token_type="human", verified_email=verified
        )
    )
    assert not submit(client, caller).json()["needs_terms"]
    assert prompt(client, caller) == SKIP
    result = action(client, caller, "yes")
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "reauth_required"
    assert prompt(client, headers)["ask"]


@pytest.mark.parametrize(
    ("kind", "count"), [("subscribers", "subscribers"), ("opt-outs", "opted_out")]
)
@pytest.mark.usefixtures("person")
def test_upload_skips_bad_addresses(client, admin, kind, count):
    result = upload(
        client,
        admin,
        kind,
        "valid@example.com",
        "",
        "invalid",
        "  ",
        "VALID@example.com",
    )
    assert result.pop("skipped") == 3
    assert result[count] == 1
    assert client.get(ADMIN, headers=admin).json() == result


@pytest.mark.parametrize(
    "data",
    [
        b"email\n",
        b"address\n",
        b"email,email\n",
        b"email\ninvalid",
        b"email\n\xff",
        b'email\n"open',
        b"email\na@example.com,b@example.com",
    ],
)
def test_invalid_upload(client, admin, data):
    response = client.post(
        ADMIN + "/subscribers", headers=admin, files={"file": ("data.csv", data)}
    )
    assert response.status_code == 422 and "@" not in response.text
    assert client.get(ADMIN, headers=admin).json()["list_updated_at"] is None


def test_upload_limit(client, admin, monkeypatch):
    monkeypatch.setattr("app.api.human.consent.MAX_UPLOAD_BYTES", 8)
    result = client.post(
        ADMIN + "/opt-outs",
        headers=admin,
        files={"file": ("file.csv", "email\na@example.com")},
    )
    assert result.status_code == 413


def test_prompt_off(client, db, tenant_a, headers):
    tenant_a.consent_terms_version = None
    db.commit()
    assert not client.get(ME, headers=headers).json()["consent"]["needs_terms"]
    result = submit(client, headers)
    assert result.status_code == 409
    assert result.json()["detail"]["code"] == "terms_not_configured"


def test_deleted_tenant_cannot_accept(client, db, tenant_a, person, headers):
    tenant_a.deleted = True
    db.commit()
    try:
        response = submit(client, headers)
        assert response.status_code == 404
        assert response.json()["detail"] == "This organization is no longer available"
        db.refresh(person)
        assert person.terms_accepted_version is None
        assert action(client, headers, "yes").status_code == 404
    finally:
        tenant_a.deleted = False
        db.commit()


def test_only_explicit_portal_choices(client, person, headers):
    via_key = auth(
        create_access_token(
            subject=person.id,
            token_type="human",
            via_api_key=True,
            verified_email=person.email,
        )
    )
    assert submit(client, via_key).status_code == 403
    assert action(client, via_key, "yes").status_code == 403
    partner = create_access_token(
        subject=person.id,
        token_type="human",
        issued_via="third_party",
        scopes=["portal:profile:write"],
    )
    assert submit(client, auth(partner)).status_code == 403
    assert action(client, auth(partner), "yes").status_code == 403
    assert action(client, headers, "invalid").status_code == 422
    assert client.get(ME, headers=headers).json()["consent"]["needs_terms"]


def test_partner_discovery_omits_consent():
    routes = SCOPE_ROUTES_REGISTRY["portal:profile:write"]
    assert any(route.path == ME for route in routes)
    assert all(
        route.path not in (f"{ME}/consent", f"{ME}/newsletter") for route in routes
    )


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
@pytest.mark.parametrize(
    "field", ["consent_terms_url", "consent_privacy_url", "newsletter_url"]
)
def test_invalid_terms_url(client, tenant_a, admin_token_tenant_a, url, field):
    result = client.patch(
        f"/api/v1/tenants/{tenant_a.id}",
        headers=auth(admin_token_tenant_a),
        json={field: url},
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
            },
        )
        assert response.status_code == 200
        db.refresh(other)
        db.refresh(person)
        assert other.terms_accepted_version is None
        assert person.terms_accepted_version == "v1"
    finally:
        db.delete(other)
        db.commit()


@pytest.fixture
def fields():
    return {
        "terms_accepted_version": "v1",
        "terms_accepted_at": "2026-01-01T00:00:00Z",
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
            assert all(getattr(human, key) is None for key in fields)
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
        submit(client, headers)
        original = person.email
        assert action(client, headers, "yes").status_code == 204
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
        assert original in client.get(EXPORT, headers=admin).text
        assert prompt(client, headers) == SKIP
        current = client.get(ME, headers=headers).json()["consent"]
        assert not current["needs_terms"]
        rejected = action(client, headers, "yes")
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
        assert action(client, fresh, "yes").status_code == 204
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
        assert client.get(ADMIN, headers=caller).status_code == 403
        for kind in ("subscribers", "opt-outs"):
            assert (
                client.post(
                    f"{ADMIN}/{kind}",
                    headers=caller,
                    files={"file": ("data.csv", "email\n")},
                ).status_code
                == 403
            )
