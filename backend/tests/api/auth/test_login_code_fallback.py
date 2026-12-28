import uuid
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from sqlmodel import Session, delete
from testcontainers.redis import RedisContainer

from app.api.auth import crud
from app.api.auth.pending_human_models import PendingHumans
from app.api.auth.schemas import HumanAuth
from app.api.human.models import Humans
from app.api.shared.enums import UserRole
from app.api.user.models import Users
from app.core import redis


@pytest.fixture(scope="module")
def cache():
    with (
        RedisContainer("redis:7-alpine") as container,
        container.get_client(decode_responses=True) as client,
    ):
        yield client


@pytest.fixture(params=["staff", "existing", "pending"])
def login(request, tenant_a, test_engine, cache, monkeypatch):
    kind = request.param
    email = f"login-{uuid.uuid4().hex}@example.com"
    tenant_id = tenant_a.id
    data = HumanAuth(
        email=email, tenant_id=tenant_id, picture_url="https://example.com/photo"
    )
    mail = AsyncMock()
    monkeypatch.setattr(crud, "get_email_service", lambda: mail)

    def online(available):
        monkeypatch.setattr(redis, "get_redis", lambda: cache if available else None)

    def issue(code, *, available=False):
        online(available)
        monkeypatch.setattr(crud, "generate_auth_code", lambda: code)
        with Session(test_engine) as db:
            if kind == "staff":
                crud.login_user(db, email)
            else:
                crud.login_human(db, data)

    def verify(code, *, available=True, origin="portal"):
        online(available)
        with Session(test_engine) as db:
            if kind == "staff":
                account = crud.authenticate_user(db, email, code)
            else:
                account = crud.authenticate_human(
                    db, email, tenant_id, code, expected_origin=origin
                )
                if kind == "pending":
                    assert account.picture_url == data.picture_url
            return account.email

    with Session(test_engine) as db:
        if kind == "staff":
            db.add(
                Users(
                    email=email,
                    tenant_id=tenant_id,
                    role=UserRole.ADMIN,
                    full_name="Test",
                )
            )
        elif kind == "existing":
            db.add(Humans(email=email, tenant_id=tenant_id))
        db.commit()
        yield issue, verify, email
        for table in (PendingHumans, Humans, Users):
            db.execute(delete(table).where(table.email == email))
        db.commit()


def test_code_survives_redis_recovery_once(login):
    issue, verify, email = login
    issue("123456")
    assert verify("123456") == email
    for available in (True, False):
        with pytest.raises(HTTPException) as error:
            verify("123456", available=available)
        assert error.value.status_code in (400, 401, 404)


def test_failed_attempts_follow_the_database_code(login):
    issue, verify, _ = login
    issue("123456")
    for attempt in range(crud.MAX_AUTH_ATTEMPTS):
        with pytest.raises(HTTPException) as error:
            verify("000000", available=attempt % 2 == 0)
        assert error.value.status_code == 401
    for available in (False, True):
        with pytest.raises(HTTPException) as error:
            verify("123456", available=available)
        assert error.value.status_code == 429


def test_redis_resend_after_wrong_attempt(login):
    issue, verify, email = login
    issue("123456", available=True)
    with pytest.raises(HTTPException) as error:
        verify("000000")
    assert error.value.status_code == 401
    issue("654321", available=True)
    with pytest.raises(HTTPException) as error:
        verify("123456")
    assert error.value.status_code == 401
    assert verify("654321") == email


def test_redis_rejection_does_not_reset_attempts(login):
    issue, verify, _ = login
    issue("123456", available=True)
    for _ in range(crud.MAX_AUTH_ATTEMPTS):
        with pytest.raises(HTTPException) as error:
            verify("000000")
        assert error.value.status_code == 401
    with pytest.raises(HTTPException) as error:
        verify("123456", available=False)
    assert error.value.detail in (
        "No authentication code pending",
        "No pending registration found",
    )
    with pytest.raises(HTTPException) as error:
        verify("123456")
    assert error.value.status_code == 429


def test_new_redis_code_supersedes_database_code(login):
    issue, verify, email = login
    issue("123456")
    issue("654321", available=True)
    with pytest.raises(HTTPException) as error:
        verify("123456")
    assert error.value.status_code == 401
    for code in ("123456", "654321"):
        with pytest.raises(HTTPException) as error:
            verify(code, available=False)
        assert error.value.detail in (
            "No authentication code pending",
            "No pending registration found",
        )
    assert verify("654321") == email
    for code in ("123456", "654321"):
        with pytest.raises(HTTPException) as error:
            verify(code)
        assert error.value.status_code == 401


@pytest.mark.parametrize("login", ["existing", "pending"], indirect=True)
def test_portal_code_cannot_be_used_by_another_flow(login):
    issue, verify, email = login
    issue("123456")
    with pytest.raises(HTTPException) as error:
        verify("123456", origin="third_party")
    assert error.value.status_code == 401
    assert verify("123456") == email


def test_expired_database_code_stays_expired(login, monkeypatch):
    issue, verify, _ = login
    monkeypatch.setattr(crud, "CODE_EXPIRATION_MINUTES", -1)
    issue("123456")
    with pytest.raises(HTTPException) as error:
        verify("123456")
    assert error.value.detail == "Code has expired"
