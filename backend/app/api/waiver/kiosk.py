import re
from datetime import UTC, datetime, timedelta
from hashlib import scrypt, sha256
from hmac import compare_digest, digest
from math import ceil
from secrets import token_bytes, token_urlsafe
from threading import BoundedSemaphore
from typing import Annotated, Self
from uuid import UUID

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    Header,
    HTTPException,
    Request,
    Response,
)
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StringConstraints, model_validator
from sqlalchemy import and_, delete, or_, update
from sqlmodel import Session, col, select

from app.api.attendee.models import AttendeeProducts, Attendees
from app.api.popup.models import Popups
from app.api.product.models import Products
from app.api.shared.enums import UserRole
from app.api.tenant.models import Tenants
from app.api.user.models import Users
from app.api.waiver import crud
from app.api.waiver.coverage import publication_policy
from app.api.waiver.http import WaiverRoute, waiver_conflict
from app.api.waiver.kiosk_models import WaiverKioskGrant, WaiverKioskSession
from app.api.waiver.models import WaiverSignature, WaiverTemplateVersion
from app.api.waiver.schemas import (
    Sha256,
    WaiverDoorStatus,
    WaiverInput,
    WaiverKioskAttendee,
    WaiverKioskReceipt,
    WaiverSign,
    WaiverStatus,
    WaiverVersionPublic,
)
from app.core.config import settings
from app.core.dependencies.users import CurrentCheckInOperatorJwtOnly, SessionDep
from app.core.security import TokenPayload, get_token_payload

router = APIRouter(route_class=WaiverRoute)
_SESSION_TTL = timedelta(hours=2)
_IDLE_TTL = timedelta(minutes=2)
_GRANT_TTL = timedelta(minutes=10)
_SCANNER_BOOTSTRAP_MAX_AGE = timedelta(minutes=15)
_DOB_ATTEMPTS = 3
_LOOKUP_WINDOW = timedelta(minutes=1)
_LOOKUP_LIMIT = 20
_PIN_ATTEMPTS = 5
_PIN_WORK = BoundedSemaphore(2)
_OPERATOR_ROLES = (
    UserRole.SUPERADMIN,
    UserRole.ADMIN,
    UserRole.OPERATOR,
    UserRole.CHECK_IN_CONTROLLER,
)
Authentication = Annotated[
    HTTPAuthorizationCredentials | None,
    Depends(HTTPBearer(auto_error=False, scheme_name="WaiverKioskBearer")),
]


class KioskPIN(WaiverInput):
    pin: Annotated[
        str, StringConstraints(min_length=6, max_length=12, pattern=r"^[0-9]+$")
    ]


class KioskUnlock(BaseModel):
    unlocked_until: datetime
    version: WaiverVersionPublic


class KioskSessionToken(KioskUnlock):
    token: str
    expires_at: datetime


class KioskSearch(WaiverInput):
    search: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=2, max_length=255, pattern=r"^[^\x00]+$"
        ),
    ]
    limit: int = Field(default=20, ge=1, le=20)


class KioskDoorLookup(WaiverInput):
    code: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True,
                min_length=1,
                max_length=128,
                pattern=r"^[^\x00]+$",
            ),
        ]
        | None
    ) = None
    attendee_id: UUID | None = None

    @model_validator(mode="after")
    def require_one_lookup(self) -> Self:
        if (self.code is None) == (self.attendee_id is None):
            raise ValueError("Supply one ticket code or attendee ID.")
        return self


class KioskHandoffRequest(WaiverInput):
    attendee_id: UUID
    version_id: UUID
    content_sha256: Sha256


class KioskHandoffToken(BaseModel):
    grant: str
    expires_at: datetime


class KioskHandoff(BaseModel):
    version: WaiverVersionPublic
    attendee: WaiverDoorStatus


def _now() -> datetime:
    return datetime.now(UTC)


def _invalid_bearer() -> HTTPException:
    return HTTPException(
        401, "Kiosk credential unavailable.", headers={"WWW-Authenticate": "Bearer"}
    )


def _grant_expired() -> HTTPException:
    return HTTPException(
        401,
        {
            "code": "grant_expired",
            "message": "The signing session ended. Ask staff to start again.",
        },
        headers={"WWW-Authenticate": "Bearer"},
    )


def _hash_token(token: str) -> str:
    return sha256(token.encode("ascii")).hexdigest()


def _credential_digest(auth: HTTPAuthorizationCredentials | None, prefix: str) -> str:
    if auth is None or len(auth.credentials) != len(prefix) + 43:
        raise _invalid_bearer()
    token = auth.credentials
    if (
        not token.startswith(prefix)
        or re.fullmatch(r"[A-Za-z0-9_-]{43}", token[len(prefix) :]) is None
    ):
        raise _invalid_bearer()
    return _hash_token(token)


def _pin_digest(pin: str, salt: str) -> str:
    if not _PIN_WORK.acquire(blocking=False):
        raise HTTPException(503, "Try again shortly.", headers={"Retry-After": "1"})
    try:
        # The application secret prevents offline PIN guessing from a table dump.
        secret_pin = digest(
            settings.SECRET_KEY.encode(),
            b"waiver-kiosk-pin:" + pin.encode("ascii"),
            "sha256",
        )
        return scrypt(
            secret_pin,
            salt=bytes.fromhex(salt),
            n=2**15,
            r=8,
            p=1,
            maxmem=64 * 1024 * 1024,
            dklen=32,
        ).hex()
    finally:
        _PIN_WORK.release()


def _issuer_active(db: Session, issuer_id: UUID, tenant_id: UUID) -> bool:
    return (
        db.exec(
            select(Users.id).where(
                Users.id == issuer_id,
                col(Users.deleted).is_(False),
                col(Users.role).in_(_OPERATOR_ROLES),
                or_(
                    Users.tenant_id == tenant_id,
                    and_(
                        col(Users.tenant_id).is_(None),
                        Users.role == UserRole.SUPERADMIN,
                    ),
                ),
                select(Tenants.id)
                .where(Tenants.id == tenant_id, col(Tenants.deleted).is_(False))
                .exists(),
            )
        ).one_or_none()
        is not None
    )


def _active_session(
    db: Session, session: WaiverKioskSession | None
) -> WaiverKioskSession:
    if (
        session is None
        or session.revoked_at is not None
        or session.expires_at <= _now()
        or not _issuer_active(db, session.issuer_user_id, session.tenant_id)
    ):
        raise _invalid_bearer()
    return session


# Kiosk credential tables are server-only. Look up the token globally using its
# digest and popup, then bind every domain query to the verified tenant and popup.
def _kiosk_session(
    db: Session, popup_id: UUID, auth: HTTPAuthorizationCredentials | None
) -> WaiverKioskSession:
    token_digest = _credential_digest(auth, "wks_")
    return _active_session(
        db,
        db.exec(
            select(WaiverKioskSession)
            .where(
                WaiverKioskSession.token_digest == token_digest,
                WaiverKioskSession.popup_id == popup_id,
            )
            .with_for_update()
        ).one_or_none(),
    )


def _handoff_grant(
    db: Session, popup_id: UUID, auth: HTTPAuthorizationCredentials | None
) -> tuple[WaiverKioskSession, WaiverKioskGrant]:
    token_digest = _credential_digest(auth, "wkg_")
    # Acquire the parent lock first, then read the grant in a fresh statement so
    # a concurrent sign, unlock or revoke cannot leave us with a stale grant.
    grant_session = (
        select(WaiverKioskGrant.session_id)
        .where(
            WaiverKioskGrant.token_digest == token_digest,
            WaiverKioskGrant.popup_id == popup_id,
        )
        .scalar_subquery()
    )
    session = _active_session(
        db,
        db.exec(
            select(WaiverKioskSession)
            .where(
                WaiverKioskSession.id == grant_session,
                WaiverKioskSession.popup_id == popup_id,
            )
            .with_for_update()
        ).one_or_none(),
    )
    grant = db.exec(
        select(WaiverKioskGrant).where(
            WaiverKioskGrant.session_id == session.id,
            WaiverKioskGrant.tenant_id == session.tenant_id,
            WaiverKioskGrant.popup_id == session.popup_id,
            WaiverKioskGrant.token_digest == token_digest,
        )
    ).one_or_none()
    if grant is None:
        raise _invalid_bearer()
    if grant.consumed_at is not None or grant.expires_at <= _now():
        raise _grant_expired()
    return session, grant


def _current_version(db: Session, popup: Popups) -> WaiverTemplateVersion:
    crud.get_template(db, popup, shared=True)
    policy = publication_policy(db, popup.tenant_id, popup.id)
    crud.require_verifiable_cutoff(policy)
    if policy.current is None:
        raise waiver_conflict(
            "version_changed", "Publish a waiver before using the kiosk."
        )
    return policy.current


def _require_version(
    version: WaiverTemplateVersion, version_id: UUID, content_sha256: str
) -> None:
    if version.id != version_id or version.content_sha256 != content_sha256:
        raise waiver_conflict(
            "version_changed", "The waiver changed. Ask staff to restart signing."
        )


def _eligible_attendee(
    db: Session, popup: Popups, attendee_id: UUID
) -> WaiverDoorStatus:
    attendee = crud.door_status(db, popup, attendee_id)
    if attendee.status == WaiverStatus.UNVERIFIABLE:
        raise waiver_conflict(
            "evidence_unverifiable", "This waiver needs staff review."
        )
    if not attendee.required or attendee.status not in (
        WaiverStatus.MISSING,
        WaiverStatus.OUTDATED,
    ):
        raise waiver_conflict("already_signed", "This attendee does not need to sign.")
    return attendee


def _require_unlocked(session: WaiverKioskSession, now: datetime) -> None:
    if session.unlocked_until is None or session.unlocked_until <= now:
        raise waiver_conflict(
            "review_changed",
            "Enter the staff PIN to unlock the kiosk.",
            status_code=423,
        )


def _charge_lookup(session: WaiverKioskSession, now: datetime) -> None:
    _require_unlocked(session, now)
    window = session.lookup_window_until
    if window is None or window <= now:
        session.lookup_window_until = now + _LOOKUP_WINDOW
        session.lookup_count = 0
    elif session.lookup_count >= _LOOKUP_LIMIT:
        raise HTTPException(
            429,
            "Too many attendee lookups.",
            headers={"Retry-After": str(ceil((window - now).total_seconds()))},
        )
    session.lookup_count += 1
    session.unlocked_until = min(session.expires_at, now + _IDLE_TTL)


@router.post("/{popup_id}/kiosk/session", status_code=201)
def create_waiver_kiosk_session(
    popup_id: UUID,
    body: KioskPIN,
    user: CurrentCheckInOperatorJwtOnly,
    db: SessionDep,
    token_payload: Annotated[TokenPayload, Depends(get_token_payload)],
    tenant_header: Annotated[UUID | None, Header(alias="X-Tenant-Id")] = None,
) -> KioskSessionToken:
    issued_at = token_payload.iat
    if issued_at is None or (
        (token_payload.scanner_session or user.role == UserRole.CHECK_IN_CONTROLLER)
        and issued_at <= _now() - _SCANNER_BOOTSTRAP_MAX_AGE
    ):
        raise HTTPException(
            401,
            "Sign in again to start the kiosk.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    tenant_id = tenant_header if user.role == UserRole.SUPERADMIN else user.tenant_id
    if tenant_id is None:
        raise HTTPException(400, "Select an organization.")
    if not _issuer_active(db, user.id, tenant_id):
        raise HTTPException(403, "Check-in operator access required.")
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, lock=True)
    version = WaiverVersionPublic.model_validate(_current_version(db, popup))
    salt = token_bytes(16).hex()
    pin_digest = _pin_digest(body.pin, salt)
    now = _now()
    # Do not wait on a request finishing an expired session while holding
    # the popup/template locks above.
    expired = (
        select(WaiverKioskSession.id)
        .where(
            WaiverKioskSession.tenant_id == tenant_id,
            WaiverKioskSession.popup_id == popup_id,
            WaiverKioskSession.issuer_user_id == user.id,
            WaiverKioskSession.expires_at <= now,
        )
        .with_for_update(skip_locked=True)
    )
    db.exec(delete(WaiverKioskSession).where(col(WaiverKioskSession.id).in_(expired)))
    token = "wks_" + token_urlsafe(32)
    result = KioskSessionToken(
        token=token,
        expires_at=now + _SESSION_TTL,
        unlocked_until=now + _IDLE_TTL,
        version=version,
    )
    db.add(
        WaiverKioskSession(
            tenant_id=tenant_id,
            popup_id=popup_id,
            issuer_user_id=user.id,
            token_digest=_hash_token(token),
            pin_salt=salt,
            pin_digest=pin_digest,
            expires_at=result.expires_at,
            unlocked_until=result.unlocked_until,
        )
    )
    db.commit()
    return result


@router.post("/{popup_id}/kiosk/unlock")
def unlock_waiver_kiosk(
    popup_id: UUID, body: KioskPIN, auth: Authentication, db: SessionDep
) -> KioskUnlock:
    session = _kiosk_session(db, popup_id, auth)
    if not compare_digest(_pin_digest(body.pin, session.pin_salt), session.pin_digest):
        session.failed_pin_attempts += 1
        exhausted = session.failed_pin_attempts >= _PIN_ATTEMPTS
        if exhausted:
            session.revoked_at = _now()
        db.commit()
        if exhausted:
            raise HTTPException(
                429, "Too many PIN attempts. Start a new kiosk session."
            )
        raise HTTPException(403, "Incorrect staff PIN.")
    popup = crud.get_popup(db, session.tenant_id, popup_id=popup_id, lock=True)
    version = WaiverVersionPublic.model_validate(_current_version(db, popup))
    now = _now()
    if session.expires_at <= now:
        raise _invalid_bearer()
    result = KioskUnlock(
        unlocked_until=min(session.expires_at, now + _IDLE_TTL), version=version
    )
    session.failed_pin_attempts = 0
    session.unlocked_until = result.unlocked_until
    db.exec(
        update(WaiverKioskGrant)
        .where(
            col(WaiverKioskGrant.session_id) == session.id,
            col(WaiverKioskGrant.tenant_id) == session.tenant_id,
            col(WaiverKioskGrant.popup_id) == popup_id,
            col(WaiverKioskGrant.consumed_at).is_(None),
        )
        .values(consumed_at=now)
    )
    db.commit()
    return result


@router.post("/{popup_id}/kiosk/revoke", status_code=204)
def revoke_waiver_kiosk(
    popup_id: UUID, auth: Authentication, db: SessionDep
) -> Response:
    session = _kiosk_session(db, popup_id, auth)
    session.revoked_at = _now()
    db.commit()
    return Response(status_code=204)


@router.post("/{popup_id}/kiosk/attendees")
def find_waiver_kiosk_attendees(
    popup_id: UUID, body: KioskSearch, auth: Authentication, db: SessionDep
) -> list[WaiverKioskAttendee]:
    session = _kiosk_session(db, popup_id, auth)
    _charge_lookup(session, _now())
    popup = crud.get_popup(db, session.tenant_id, popup_id=popup_id)
    results = crud.search_kiosk_attendees(
        db, popup, search=body.search, limit=body.limit
    )
    _require_unlocked(session, _now())
    db.commit()
    return results


@router.post("/{popup_id}/door")
def lookup_waiver_kiosk_door(
    popup_id: UUID, body: KioskDoorLookup, auth: Authentication, db: SessionDep
) -> WaiverDoorStatus:
    session = _kiosk_session(db, popup_id, auth)
    _charge_lookup(session, _now())
    popup = crud.get_popup(db, session.tenant_id, popup_id=popup_id)
    attendee_id = body.attendee_id
    if body.code is not None:
        matches = db.exec(
            select(AttendeeProducts.attendee_id)
            .join(Products, col(AttendeeProducts.product_id) == col(Products.id))
            .where(
                AttendeeProducts.tenant_id == session.tenant_id,
                AttendeeProducts.check_in_code == body.code.upper(),
                col(AttendeeProducts.revoked_at).is_(None),
                Products.tenant_id == session.tenant_id,
                Products.popup_id == popup_id,
            )
            .distinct()
            .limit(2)
        ).all()
        attendee_id = matches[0] if len(matches) == 1 else None
    try:
        if attendee_id is None:
            raise HTTPException(404, "Allocated ticket not found.")
        result = crud.door_status(db, popup, attendee_id)
    except HTTPException:
        # Misses count as lookups too; do not release the lock before querying.
        db.commit()
        raise
    _require_unlocked(session, _now())
    db.commit()
    return result


@router.post("/{popup_id}/kiosk/handoff", status_code=201)
def create_waiver_kiosk_handoff(
    popup_id: UUID, body: KioskHandoffRequest, auth: Authentication, db: SessionDep
) -> KioskHandoffToken:
    session = _kiosk_session(db, popup_id, auth)
    _charge_lookup(session, _now())
    popup = crud.get_popup(db, session.tenant_id, popup_id=popup_id, lock=True)
    try:
        _require_version(
            _current_version(db, popup), body.version_id, body.content_sha256
        )
        _eligible_attendee(db, popup, body.attendee_id)
    except HTTPException:
        db.commit()
        raise
    now = _now()
    _require_unlocked(session, now)
    db.exec(
        delete(WaiverKioskGrant).where(
            col(WaiverKioskGrant.session_id) == session.id,
            col(WaiverKioskGrant.tenant_id) == session.tenant_id,
            col(WaiverKioskGrant.popup_id) == popup_id,
        )
    )
    result = KioskHandoffToken(
        grant="wkg_" + token_urlsafe(32),
        expires_at=min(session.expires_at, now + _GRANT_TTL),
    )
    session.unlocked_until = None
    db.add(
        WaiverKioskGrant(
            tenant_id=session.tenant_id,
            popup_id=popup_id,
            session_id=session.id,
            attendee_id=body.attendee_id,
            version_id=body.version_id,
            content_sha256=body.content_sha256,
            token_digest=_hash_token(result.grant),
            expires_at=result.expires_at,
        )
    )
    db.commit()
    return result


@router.get("/{popup_id}/kiosk/handoff")
def get_waiver_kiosk_handoff(
    popup_id: UUID, auth: Authentication, db: SessionDep
) -> KioskHandoff:
    session, grant = _handoff_grant(db, popup_id, auth)
    popup = crud.get_popup(db, session.tenant_id, popup_id=popup_id, lock=True)
    version = _current_version(db, popup)
    _require_version(version, grant.version_id, grant.content_sha256)
    attendee = _eligible_attendee(db, popup, grant.attendee_id)
    if grant.expires_at <= _now():
        raise _grant_expired()
    return KioskHandoff(
        version=WaiverVersionPublic.model_validate(version), attendee=attendee
    )


@router.post("/{popup_id}/kiosk/handoff/cancel", status_code=204)
def cancel_waiver_kiosk_handoff(
    popup_id: UUID, auth: Authentication, db: SessionDep
) -> Response:
    _, grant = _handoff_grant(db, popup_id, auth)
    grant.consumed_at = _now()
    db.commit()
    return Response(status_code=204)


@router.post("/{popup_id}/kiosk/{attendee_id}/sign", status_code=201)
def sign_waiver_kiosk_handoff(
    popup_id: UUID,
    attendee_id: UUID,
    body: WaiverSign,
    request: Request,
    auth: Authentication,
    db: SessionDep,
    background_tasks: BackgroundTasks,
) -> WaiverKioskReceipt:
    from app.api.waiver.router import _actor, _commit_signature, _confirm_signature

    session, grant = _handoff_grant(db, popup_id, auth)
    if grant.attendee_id != attendee_id:
        raise _invalid_bearer()
    if (
        grant.version_id != body.version_id
        or grant.content_sha256 != body.content_sha256
    ):
        raise waiver_conflict(
            "version_changed", "The waiver changed. Ask staff to restart signing."
        )
    popup = crud.get_popup(db, session.tenant_id, popup_id=popup_id, lock=True)
    _require_version(
        _current_version(db, popup), grant.version_id, grant.content_sha256
    )
    # Serialize the eligibility check with portal and other kiosk executions.
    locked = db.exec(
        select(Attendees.id, Attendees.email)
        .where(
            Attendees.id == attendee_id,
            Attendees.tenant_id == session.tenant_id,
            Attendees.popup_id == popup_id,
        )
        .with_for_update()
    ).one_or_none()
    if locked is None:
        raise _invalid_bearer()
    _eligible_attendee(db, popup, attendee_id)

    def consume_grant(_: WaiverSignature) -> None:
        now = _now()
        if grant.expires_at <= now:
            raise _grant_expired()
        grant.consumed_at = now

    tenant_id = session.tenant_id
    issuer_id = session.issuer_user_id
    try:
        result, created = _commit_signature(
            db,
            popup,
            _actor(request, user_id=issuer_id),
            body,
            kiosk_attendee_id=attendee_id,
            kiosk_grant_id=grant.id,
            before_commit=consume_grant,
        )
    except crud.WaiverDOBMismatch:
        now = _now()
        grant.failed_dob_attempts += 1
        exhausted = grant.failed_dob_attempts >= _DOB_ATTEMPTS
        spent = exhausted or grant.expires_at <= now
        if spent:
            grant.consumed_at = now
        db.commit()
        if exhausted:
            raise HTTPException(
                401,
                {
                    "code": "dob_attempts_exhausted",
                    "message": "Too many incorrect dates of birth. Ask staff to start again.",
                },
                headers={"WWW-Authenticate": "Bearer"},
            ) from None
        if spent:
            raise _grant_expired() from None
        raise
    if created:
        background_tasks.add_task(
            _confirm_signature,
            db.get_bind().engine,
            tenant_id,
            result,
            crud.WaiverActor(user_id=issuer_id),
            locked.email,
        )
    return WaiverKioskReceipt(id=result.id, status=WaiverStatus.SIGNED)
