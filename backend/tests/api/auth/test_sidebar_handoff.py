"""Sidebar launches use the native PKCE grant without requiring a custom home."""

import secrets
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

from app.api.third_party_app import crud
from app.api.third_party_sso.models import (
    PopupThirdPartyApps,
    ThirdPartyAuthorizationCodes,
)
from app.api.third_party_sso.service import code_hash, pkce_challenge
from app.core.config import settings

EXCHANGE = "/api/v1/auth/human/third-party/sso/handoff"
ORIGIN = "https://partner.example"


@pytest.fixture
def sidebar(db, setup_sso):
    _, popup, app, _, token = setup_sso
    popup.custom_home_enabled = False
    popup.sidebar_config = {
        "app_links": [{"app_id": str(app.id), "label": "Housing", "url": ORIGIN + "/"}]
    }
    db.add(popup)
    db.commit()
    path = f"/api/v1/popups/portal/{popup.slug}/apps/{app.id}"
    return path, {"Authorization": f"Bearer {token}"}


@pytest.fixture
def exchange(client, setup_sso, sidebar):
    _, popup, app, key, _ = setup_sso
    path, auth = sidebar
    assert client.get(path + "/launch", headers=auth).status_code == 404
    launch = client.get(path + "/launch?sidebar=true", headers=auth)
    assert launch.status_code == 200
    assert launch.json()["start_url"] == app.sso_start_url
    verifier = secrets.token_urlsafe(32)
    state = secrets.token_urlsafe(32)
    issued = client.post(
        path + "/authorization-codes?sidebar=true",
        headers=auth,
        json={
            "state": state,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
        },
    )
    assert issued.status_code == 200
    assert issued.headers["cache-control"] == "no-store"
    target = urlsplit(issued.json()["redirect_url"])
    assert target._replace(fragment="").geturl() == app.sso_redirect_uri
    fragment = parse_qs(target.fragment)
    assert fragment["state"] == [state]
    return {
        "headers": {"X-Third-Party-Api-Key": key},
        "json": {
            "code": fragment["code"][0],
            "code_verifier": verifier,
            "redirect_uri": app.sso_redirect_uri,
            "audience": ORIGIN,
            "tenant_id": str(popup.tenant_id),
            "popup_id": str(popup.id),
        },
    }


def test_single_use_identity_and_disconnect(client, db, setup_sso, exchange):
    human, popup, app, _, _ = setup_sso
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: client.post(EXCHANGE, **exchange), range(2)))
    assert sorted(r.status_code for r in results) == [200, 400]
    winner = next(r for r in results if r.status_code == 200)
    assert winner.headers["cache-control"] == "no-store"
    auth = {"Authorization": "Bearer " + winner.json()["access_token"]}
    profile = client.get("/api/v1/humans/me", headers=auth)
    assert profile.status_code == 200
    assert profile.json()["email"] == human.email
    assert client.post(EXCHANGE, **exchange).status_code == 400
    link = db.get(PopupThirdPartyApps, (popup.id, app.id))
    link.enabled = False
    db.add(link)
    db.commit()
    assert client.get("/api/v1/humans/me", headers=auth).status_code == 401


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("audience", ORIGIN + ".invalid"),
        ("tenant_id", str(uuid.UUID(int=1))),
        ("popup_id", str(uuid.UUID(int=2))),
        ("redirect_uri", ORIGIN + "/other"),
        ("code_verifier", "x" * 43),
    ],
)
def test_wrong_binding_does_not_consume(client, exchange, field, value):
    response = client.post(
        EXCHANGE,
        headers=exchange["headers"],
        json={**exchange["json"], field: value},
    )
    assert response.status_code == 400
    assert client.post(EXCHANGE, **exchange).status_code == 200


@pytest.mark.parametrize("other_tenant", [False, True])
def test_wrong_app(client, db, tenant_a, tenant_b, exchange, other_tenant):
    other, key = crud.create(
        db,
        tenant_b.id if other_tenant else tenant_a.id,
        name=f"other-{uuid.uuid4().hex}",
        allowed_token_scopes=[],
        allowed_api_key_scopes=[],
    )
    try:
        response = client.post(
            EXCHANGE, headers={"X-Third-Party-Api-Key": key}, json=exchange["json"]
        )
        assert response.status_code == 400
    finally:
        db.delete(other)
        db.commit()


def test_no_portal_session(client, sidebar):
    path, _ = sidebar
    assert client.get(path + "/launch?sidebar=true").status_code == 401
    response = client.post(
        path + "/authorization-codes?sidebar=true",
        json={
            "state": secrets.token_urlsafe(32),
            "code_challenge": secrets.token_urlsafe(32),
            "code_challenge_method": "S256",
        },
    )
    assert response.status_code == 401


@pytest.mark.parametrize(
    "change", ["missing", "callback", "start", "disabled", "hidden"]
)
def test_registration_required(client, db, setup_sso, sidebar, change):
    _, popup, app, _, _ = setup_sso
    path, auth = sidebar
    if change == "hidden":
        popup.visible_in_portal = False
        db.add(popup)
    elif change == "missing":
        popup.sidebar_config = {"layout": []}
        db.add(popup)
    elif change == "disabled":
        link = db.get(PopupThirdPartyApps, (popup.id, app.id))
        link.enabled = False
        db.add(link)
    else:
        if change == "callback":
            app.sso_redirect_uri = "https://elsewhere.example/callback"
        else:
            app.sso_start_url = "https://elsewhere.example/start"
        db.add(app)
    db.commit()
    assert client.get(path + "/launch?sidebar=true", headers=auth).status_code == 404


@pytest.fixture
def long_ttl(monkeypatch):
    monkeypatch.setattr(settings, "SSO_CODE_EXPIRE_SECONDS", 300)


@pytest.mark.usefixtures("long_ttl")
def test_expiry_cap_and_expired_code(client, db, exchange):
    row = db.get(ThirdPartyAuthorizationCodes, code_hash(exchange["json"]["code"]))
    assert row.expires_at <= row.created_at + timedelta(seconds=60)
    with patch("app.api.third_party_sso.service.datetime", wraps=datetime) as clock:
        clock.now.return_value = row.expires_at
        assert client.post(EXCHANGE, **exchange).status_code == 400


def test_signed_record_and_no_downgrade(client, db, exchange):
    body = exchange["json"]
    unsigned = body["code"].split(".")[0]
    legacy = client.post(
        "/api/v1/auth/human/third-party/sso/exchange",
        headers=exchange["headers"],
        json={**body, "code": unsigned},
    )
    assert legacy.status_code == 400
    row = db.get(ThirdPartyAuthorizationCodes, code_hash(body["code"]))
    row.expires_at += timedelta(seconds=30)
    db.add(row)
    db.commit()
    assert client.post(EXCHANGE, **exchange).status_code == 400
