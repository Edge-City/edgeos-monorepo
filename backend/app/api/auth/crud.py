import uuid

from fastapi import HTTPException, status
from loguru import logger
from sqlmodel import Session, select

from app.api.auth.pending_human_models import PendingHumans
from app.api.auth.schemas import HumanAuth
from app.api.auth.utils import (
    create_code_expiration,
    generate_auth_code,
    is_code_valid,
)
from app.api.human.models import Humans
from app.api.shared.enums import HumanRating, UserRole
from app.api.tenant.models import Tenants
from app.api.user.crud import users_crud
from app.api.user.models import Users
from app.core.concurrency import run_async
from app.core.config import settings
from app.core.logging import recipient_ref
from app.core.redis import (
    AUTH_CODE_MISSING,
    auth_code_store,
    is_redis_available,
    login_rate_limiter,
    pending_human_store,
)
from app.services.email import (
    LoginCodeHumanContext,
    LoginCodeUserContext,
    get_email_service,
)
from app.utils.email import email_equals

MAX_AUTH_ATTEMPTS = 5
CODE_EXPIRATION_MINUTES = 15

# Machine-readable detail returned when a user's tenant is suspended
# (expired self-serve trial). The frontend shows a "talk to us" screen.
TRIAL_ENDED_DETAIL = "trial_ended"


def check_tenant_not_suspended(session: Session, tenant_id: uuid.UUID | None) -> None:
    """Raise 403 trial_ended when the user's tenant is suspended.

    Suspension is reversible (expired trial): data and credentials are kept,
    but backoffice logins are blocked until the tenant is reactivated.
    Users without a tenant (superadmins) are never blocked.
    """
    if tenant_id is None:
        return
    tenant = session.get(Tenants, tenant_id)
    if tenant is not None and tenant.suspended_at is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=TRIAL_ENDED_DETAIL,
        )


def check_rate_limit(identifier: str) -> None:
    """Check rate limit and raise exception if exceeded."""
    is_allowed, remaining = login_rate_limiter.is_allowed(identifier)
    if not is_allowed:
        ttl = login_rate_limiter.get_ttl(identifier)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many login attempts. Please try again in {ttl // 60} minutes.",
            headers={"Retry-After": str(ttl)},
        )


def _clear_database_code(session: Session, account: Users | Humans) -> None:
    account.auth_code = None
    account.code_expiration = None
    account.auth_attempts = 0
    if isinstance(account, Humans):
        account.auth_code_origin = None
    session.commit()


def _redis_verified(result: tuple[bool, str] | None) -> bool:
    """Only an unavailable store or an actual miss permits database lookup."""
    if result is None:
        return False
    valid, error = result
    if valid:
        return True
    if error == AUTH_CODE_MISSING:
        return False
    raise HTTPException(status_code=429 if "Maximum" in error else 401, detail=error)


def _verify_account_code(
    session: Session,
    account: Users | Humans,
    code: str,
    redis_result: tuple[bool, str] | None,
    expected_origin: str = "portal",
) -> None:
    if _redis_verified(redis_result):
        # Codes issued before this change can still have an older database
        # copy. Never expose it when Redis consumes its key.
        if account.auth_code and (
            not isinstance(account, Humans)
            or (account.auth_code_origin or "portal") == expected_origin
        ):
            _clear_database_code(session, account)
        return
    if account.auth_code:
        # Re-read under lock: a simultaneous submission may have consumed
        # this code or incremented its counter since the account lookup.
        identity = account.email, account.tenant_id
        session.refresh(account, with_for_update=True)
        if identity != (account.email, account.tenant_id):
            raise HTTPException(401, detail="Authentication failed")
    if not account.auth_code or not account.code_expiration:
        if redis_result is not None:
            raise HTTPException(401, detail=AUTH_CODE_MISSING)
        raise HTTPException(400, detail="No authentication code pending")
    if account.auth_attempts >= MAX_AUTH_ATTEMPTS:
        raise HTTPException(
            429,
            detail="Maximum authentication attempts exceeded. Please request a new code.",
        )
    if (
        isinstance(account, Humans)
        and (account.auth_code_origin or "portal") != expected_origin
    ):
        raise HTTPException(401, detail="Invalid authentication code")
    valid, error = is_code_valid(account.auth_code, code, account.code_expiration)
    if not valid:
        account.auth_attempts += 1
        session.commit()
        raise HTTPException(401, detail=error)
    _clear_database_code(session, account)


def login_user(
    session: Session,
    email: str,
    allowed_roles: set[UserRole] | None = None,
) -> tuple[str, int]:
    # Rate limit by email
    check_rate_limit(f"user:{email.lower()}")

    # Backoffice emails are globally unique, so this is the one active user.
    user = users_crud.get_active_by_email(session, email)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Role allow-list is enforced PRE-OTP so disallowed users never receive a
    # code they could not redeem. The 404 mirrors the unknown-email branch above
    # to keep responses indistinguishable and prevent role enumeration via this
    # surface. authenticate_user() re-checks as defense-in-depth.
    if allowed_roles is not None and user.role not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Suspended tenant (expired trial): block PRE-OTP so the user never
    # receives a code they could not redeem.
    check_tenant_not_suspended(session, user.tenant_id)

    auth_code = generate_auth_code()

    # Try Redis first, fall back to database
    if is_redis_available() and auth_code_store.store_user_code(user.id, auth_code):
        if user.auth_code:
            _clear_database_code(session, user)
        logger.debug("Auth code stored in Redis for user: {}", recipient_ref(email))
    else:
        # Fall back to database storage
        code_expiration = create_code_expiration(CODE_EXPIRATION_MINUTES)
        user.auth_code = auth_code
        user.code_expiration = code_expiration
        user.auth_attempts = 0
        session.add(user)
        session.commit()
        logger.debug("Auth code stored in database for user: {}", recipient_ref(email))

    if user.tenant_id:
        tenant = session.get(Tenants, user.tenant_id)
        if not tenant:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Tenant not found",
            )
        from_address = tenant.sender_email
        from_name = tenant.sender_name
        tenant_name = tenant.name
    else:
        from_address = settings.SENDER_EMAIL
        from_name = settings.SENDER_NAME
        tenant_name = settings.PROJECT_NAME

    email_service = get_email_service()
    success = run_async(
        email_service.send_login_code_user,
        to=email,
        subject=f"Your Login Code - {tenant_name}",
        context=LoginCodeUserContext(
            user_name=user.full_name,
            tenant_name=tenant_name,
            auth_code=auth_code,
            expiration_minutes=CODE_EXPIRATION_MINUTES,
        ),
        tenant_id=user.tenant_id,
        from_address=from_address,
        from_name=from_name,
        db_session=session,
    )

    if not success:
        logger.error("Failed to send auth code email to {}", recipient_ref(email))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send authentication code",
        )

    logger.info("Auth code sent to user: {}", recipient_ref(email))
    return email, CODE_EXPIRATION_MINUTES


def authenticate_user(
    session: Session,
    email: str,
    code: str,
    allowed_roles: set[UserRole]
    | None = None,  # if set, role must be in this set after OTP success
) -> Users:
    user = users_crud.get_active_by_email(session, email)

    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    # Suspended tenant (expired trial): reject before consuming the OTP so a
    # code issued pre-suspension cannot mint a session.
    check_tenant_not_suspended(session, user.tenant_id)

    redis_result = (
        auth_code_store.verify_user_code(user.id, code)
        if is_redis_available()
        else None
    )
    _verify_account_code(session, user, code, redis_result)

    # Defense-in-depth: re-check role allow-list after OTP success. Returns 404
    # (mirroring the unknown-email branch) so role enumeration is not possible
    # even if a caller bypasses login_user. OTP is already consumed at this point.
    if allowed_roles is not None and user.role not in allowed_roles:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found",
        )

    logger.info("User authenticated successfully: {}", recipient_ref(email))
    return user


def _send_human_code(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    human: "Humans",
    origin: str = "portal",
) -> tuple[str, int]:
    """Generate and send an OTP for an already-resolved human record.

    Shared by login_human (existing-human branch) and login_existing_human
    (third-party surface). Never creates a pending row — callers are
    responsible for ensuring the human record already exists.

    `origin` tags the code so the verify path can enforce flow isolation
    (a third-party code cannot be redeemed via the portal flow). Defaults
    to "portal" to keep the regular human login backwards-compatible.

    Returns (email, CODE_EXPIRATION_MINUTES).
    """
    auth_code = generate_auth_code()
    tenant = session.get(Tenants, tenant_id)
    recipient = human.email

    if is_redis_available() and auth_code_store.store_human_code(
        tenant_id, human.email, auth_code, is_pending=False, origin=origin
    ):
        if human.auth_code and (human.auth_code_origin or "portal") == origin:
            _clear_database_code(session, human)
        logger.debug(
            "Auth code stored in Redis for existing human: {}",
            recipient_ref(human.email),
        )
    else:
        # Serialize fallback issuance with email edits. Never attach a code
        # for the original recipient to a row that has since changed address.
        session.refresh(human, with_for_update=True)
        if human.email != recipient:
            raise HTTPException(status_code=401, detail="Authentication failed")
        code_expiration = create_code_expiration(CODE_EXPIRATION_MINUTES)
        human.auth_code = auth_code
        human.code_expiration = code_expiration
        human.auth_attempts = 0
        human.auth_code_origin = origin
        session.add(human)
        session.commit()

    email_service = get_email_service()
    success = run_async(
        email_service.send_login_code_human,
        to=recipient,
        subject=f"Your Login Code - {tenant.name if tenant else settings.PROJECT_NAME}",
        context=LoginCodeHumanContext(
            first_name=human.display_name,
            tenant_name=tenant.name if tenant else settings.PROJECT_NAME,
            auth_code=auth_code,
            expiration_minutes=CODE_EXPIRATION_MINUTES,
        ),
        tenant_id=tenant_id,
        from_address=tenant.sender_email if tenant else settings.SENDER_EMAIL,
        from_name=tenant.sender_name if tenant else settings.SENDER_NAME,
        db_session=session,
    )

    if not success:
        logger.error("Failed to send auth code email to {}", recipient_ref(recipient))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send authentication code",
        )

    logger.info("Auth code sent to human: {}", recipient_ref(recipient))
    return recipient, CODE_EXPIRATION_MINUTES


def login_existing_human(
    session: Session,
    *,
    tenant_id: uuid.UUID,
    email: str,
) -> tuple[str, int]:
    """Send OTP for an EXISTING human. Never creates a pending row.

    Used by the third-party login surface where the partner has already
    onboarded the user out-of-band and only needs portal access.

    On unknown email raises 401 to keep the response indistinguishable
    from the invalid-api-key case (non-disclosing per REQ-TP-03).
    """
    check_rate_limit(f"third_party_human:{tenant_id}:{email.lower()}")

    existing = session.exec(
        select(Humans).where(
            email_equals(Humans.email, email),
            Humans.tenant_id == tenant_id,
        )
    ).first()

    if not existing:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed",
        )

    return _send_human_code(
        session, tenant_id=tenant_id, human=existing, origin="third_party"
    )


def login_human(
    session: Session,
    data: HumanAuth,
) -> tuple[str, int]:
    # Rate limit by tenant + email combination
    check_rate_limit(f"human:{data.tenant_id}:{data.email.lower()}")

    # Check if human already exists
    statement = select(Humans).where(
        email_equals(Humans.email, data.email),
        Humans.tenant_id == data.tenant_id,
    )
    existing_human = session.exec(statement).first()

    tenant = session.get(Tenants, data.tenant_id)

    if existing_human:
        # Delegate to shared helper — sends code for the resolved human record
        return _send_human_code(
            session,
            tenant_id=data.tenant_id,
            human=existing_human,
        )

    # Human doesn't exist: create pending record
    auth_code = generate_auth_code()
    pending_statement = (
        select(PendingHumans)
        .where(
            email_equals(PendingHumans.email, data.email),
            PendingHumans.tenant_id == data.tenant_id,
        )
        .with_for_update()
    )
    pending_human = session.exec(pending_statement).first()
    if (
        is_redis_available()
        and pending_human_store.store(
            tenant_id=data.tenant_id,
            email=data.email,
            picture_url=data.picture_url,
            red_flag=False,
        )
        and auth_code_store.store_human_code(
            data.tenant_id, data.email, auth_code, is_pending=True
        )
    ):
        if pending_human:
            session.delete(pending_human)
            session.commit()
        logger.debug("Pending human stored in Redis: {}", recipient_ref(data.email))
    else:
        code_expiration = create_code_expiration(CODE_EXPIRATION_MINUTES)

        if pending_human:
            # Update existing pending record with new auth code
            pending_human.auth_code = auth_code
            pending_human.code_expiration = code_expiration
            pending_human.attempts = 0
            pending_human.picture_url = data.picture_url
            pending_human.red_flag = False
        else:
            # Create new pending record (minimal data)
            pending_human = PendingHumans(
                tenant_id=data.tenant_id,
                email=data.email,
                auth_code=auth_code,
                code_expiration=code_expiration,
                picture_url=data.picture_url,
                red_flag=False,
                attempts=0,
            )

        session.add(pending_human)
        session.commit()

    # Send email with code (use email as greeting since no name yet)
    email_service = get_email_service()
    success = run_async(
        email_service.send_login_code_human,
        to=data.email,
        subject=f"Your Verification Code - {tenant.name if tenant else settings.PROJECT_NAME}",
        context=LoginCodeHumanContext(
            first_name=data.email.split("@")[0],  # Use email prefix as fallback
            tenant_name=tenant.name if tenant else settings.PROJECT_NAME,
            auth_code=auth_code,
            expiration_minutes=CODE_EXPIRATION_MINUTES,
        ),
        tenant_id=data.tenant_id,
        from_address=tenant.sender_email if tenant else settings.SENDER_EMAIL,
        from_name=tenant.sender_name if tenant else settings.SENDER_NAME,
        db_session=session,
    )

    if not success:
        logger.error("Failed to send auth code email to {}", recipient_ref(data.email))
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to send verification code",
        )

    logger.info("Auth code sent to pending human: {}", recipient_ref(data.email))
    return data.email, CODE_EXPIRATION_MINUTES


def _link_pending_attendees_after_auth(session: Session, human: Humans) -> None:
    """Best-effort repair after email verification, isolated from authentication."""
    from app.api.attendee.crud import attendees_crud

    human_id = human.id
    try:
        with session.begin_nested():
            linked = attendees_crud.link_attendees_to_human(
                session,
                human_id=human_id,
                email=human.email,
                tenant_id=human.tenant_id,
                commit=False,
            )
        session.commit()
        if linked:
            logger.info("Linked {} pending attendee(s) to human {}", linked, human_id)
    except Exception:
        session.rollback()
        logger.exception("Pending attendee resolution failed for human {}", human_id)


def authenticate_human(
    session: Session,
    email: str,
    tenant_id: uuid.UUID,
    code: str,
    expected_origin: str = "portal",
) -> Humans:
    """
    Verify authentication code for a human.

    If human exists: authenticate using human record (like user authentication).
    If human doesn't exist: create human from pending record after validation.

    `expected_origin` scopes verification to codes that were emitted by the
    matching flow (portal vs third_party). Codes stored with a different
    origin will not be found in Redis (different key prefix) and will fail
    the DB-fallback origin check. The pending-human branch is portal-only.

    Legacy compat: a row whose `auth_code_origin` is NULL is treated as
    portal-origin so in-flight codes from before the upgrade still work.
    """
    # First check if human already exists
    human_statement = select(Humans).where(
        email_equals(Humans.email, email),
        Humans.tenant_id == tenant_id,
    )
    existing_human = session.exec(human_statement).first()

    if existing_human:
        redis_result = (
            auth_code_store.verify_human_code(
                tenant_id, email, code, is_pending=False, origin=expected_origin
            )
            if is_redis_available()
            else None
        )
        _verify_account_code(
            session, existing_human, code, redis_result, expected_origin
        )

        _link_pending_attendees_after_auth(session, existing_human)
        logger.info("Human authenticated successfully: {}", recipient_ref(email))
        return existing_human

    # Pending registrations belong exclusively to the portal flow.
    if expected_origin != "portal":
        raise HTTPException(401, detail="Invalid authentication code")
    redis_result = (
        auth_code_store.verify_human_code(tenant_id, email, code, is_pending=True)
        if is_redis_available()
        else None
    )
    if _redis_verified(redis_result):
        # Get pending human data from Redis
        pending_data = pending_human_store.get(tenant_id, email)
        if not pending_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No pending registration found",
            )

        # Create actual human record
        human = Humans(
            tenant_id=pending_data["tenant_id"],
            email=pending_data["email"],
            picture_url=pending_data["picture_url"],
            rating=HumanRating.UNRATED,
        )

        session.add(human)
        session.commit()
        session.refresh(human)

        # Clean up Redis
        pending_human_store.delete(tenant_id, email)
    else:
        # Fall back to database pending human flow
        pending_statement = select(PendingHumans).where(
            email_equals(PendingHumans.email, email),
            PendingHumans.tenant_id == tenant_id,
        )
        pending_human = session.exec(
            pending_statement.with_for_update().execution_options(
                populate_existing=True
            )
        ).first()

        if not pending_human:
            if redis_result is not None:
                raise HTTPException(401, detail=AUTH_CODE_MISSING)
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No pending registration found",
            )

        # Check max attempts
        if pending_human.attempts >= MAX_AUTH_ATTEMPTS:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Maximum verification attempts exceeded. Please request a new code.",
            )

        # Validate code
        is_valid, error_message = is_code_valid(
            stored_code=pending_human.auth_code,
            provided_code=code,
            expiration=pending_human.code_expiration,
        )

        if not is_valid:
            # Increment attempts
            pending_human.attempts += 1
            session.add(pending_human)
            session.commit()

            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=error_message,
            )

        # Create actual human record (minimal - profile data comes from Applications)
        human = Humans(
            tenant_id=pending_human.tenant_id,
            email=pending_human.email,
            picture_url=pending_human.picture_url,
            rating=HumanRating.UNRATED,
        )

        session.add(human)

        # Delete pending human record
        session.delete(pending_human)

        session.commit()
        session.refresh(human)

    _link_pending_attendees_after_auth(session, human)

    # Whitelist auto-join: if this email was whitelisted to any group (e.g. a
    # leader invited it before signup), add the new human to those groups.
    # Best-effort — a failure here must never block authentication.
    from app.api.human.crud import resolve_whitelist_memberships

    try:
        resolve_whitelist_memberships(session, human)
    except Exception:
        logger.exception(
            "Whitelist resolution failed for human {} — signup continues", human.id
        )

    logger.info(
        "Human created and authenticated successfully: {}", recipient_ref(email)
    )
    return human
