import base64
import hashlib
import hmac
import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode, urlsplit

from fastapi import HTTPException
from loguru import logger
from sqlalchemy import delete
from sqlmodel import Session, select

from app.api.human.models import Humans
from app.api.popup.home import get_accessible_home, get_visible_popup
from app.api.popup.models import Popups
from app.api.third_party_app.models import ThirdPartyApps
from app.api.third_party_app.sso_urls import validate_sso_pair
from app.api.third_party_auth.service import issue_pair
from app.api.third_party_sso.models import (
    PopupThirdPartyApps,
    ThirdPartyAuthorizationCodes,
)
from app.api.third_party_sso.schemas import (
    AuthorizationCodeRequest,
    SidebarExchangeRequest,
    SSOExchangePublic,
    SSOExchangeRequest,
)
from app.core.config import settings
from app.core.security import THIRD_PARTY_TOKEN_SCOPES_MAX


def code_hash(code: str) -> str:
    return hashlib.sha256(code.encode("ascii")).hexdigest()


def pkce_challenge(verifier: str) -> str:
    return (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .rstrip(b"=")
        .decode("ascii")
    )


def require_enabled_app(
    db: Session, popup: Popups, app_id: uuid.UUID
) -> ThirdPartyApps:
    app = db.get(ThirdPartyApps, app_id, populate_existing=True)
    link = db.get(PopupThirdPartyApps, (popup.id, app_id), populate_existing=True)
    if (
        not app
        or app.tenant_id != popup.tenant_id
        or not app.active
        or app.revoked_at
        or not link
        or link.tenant_id != popup.tenant_id
        or not link.enabled
        or not app.sso_start_url
        or not app.sso_redirect_uri
    ):
        raise HTTPException(status_code=404, detail="App not available")
    try:
        validate_sso_pair(app.sso_start_url, app.sso_redirect_uri)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="App not available") from exc
    if set(app.allowed_token_scopes) - set(THIRD_PARTY_TOKEN_SCOPES_MAX):
        raise HTTPException(status_code=500, detail="Invalid app scope configuration")
    return app


def _origin(url: str) -> str:
    parsed = urlsplit(url)
    return f"{parsed.scheme}://{parsed.netloc}"


def email_sign_in_url(app: ThirdPartyApps) -> str:
    """Only the registered HTTPS origin; never a destination from navigation JSON."""
    start, callback = app.sso_start_url, app.sso_redirect_uri
    try:
        validate_sso_pair(start, callback)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="App not available") from exc
    if (
        not start
        or not callback
        or not start.startswith("https://")
        or _origin(start) != _origin(callback)
    ):
        raise HTTPException(status_code=404, detail="App not available")
    return _origin(start) + "/?signin=edgeos"


def sidebar_enabled(popup: Popups, app: ThirdPartyApps) -> bool:
    """Only a marked link on the registered HTTPS origin can opt in."""
    links = (popup.sidebar_config or {}).get("app_links")
    if not popup.visible_in_portal or not isinstance(links, list):
        return False
    origin = _origin(app.sso_redirect_uri)
    return (
        origin.startswith("https://")
        and _origin(app.sso_start_url) == origin
        and any(
            isinstance(link, dict)
            and link.get("app_id") == str(app.id)
            and link.get("url") == origin + "/"
            for link in links
        )
    )


def launch_target(
    db: Session,
    slug: str,
    tenant_id: uuid.UUID,
    human_id: uuid.UUID,
    app_id: uuid.UUID,
    sidebar: bool,
) -> tuple[Popups, ThirdPartyApps]:
    if sidebar:
        popup = get_visible_popup(db, slug, tenant_id, human_id)
    else:
        popup, _ = get_accessible_home(db, slug, tenant_id, human_id)
    app = require_enabled_app(db, popup, app_id)
    if sidebar and not sidebar_enabled(popup, app):
        raise HTTPException(status_code=404, detail="App not available")
    return popup, app


def _signed_code(nonce: str, row: ThirdPartyAuthorizationCodes) -> str:
    # The browser receives no claims. Sign the canonical server-side record,
    # including the audience (the exact origin registered for both SSO URLs).
    message = json.dumps(
        [
            "edgeos:sidebar:v1",
            nonce,
            str(row.tenant_id),
            str(row.popup_id),
            str(row.human_id),
            str(row.app_id),
            _origin(row.redirect_uri),
            row.redirect_uri,
            row.code_challenge,
            row.scopes,
            row.expires_at.astimezone(UTC).isoformat(),
        ],
        separators=(",", ":"),
    )
    mac = hmac.digest(settings.SECRET_KEY.encode(), message.encode(), "sha256")
    return nonce + "." + base64.urlsafe_b64encode(mac).decode("ascii").rstrip("=")


def issue_code(
    db: Session,
    popup: Popups,
    app: ThirdPartyApps,
    human_id: uuid.UUID,
    body: AuthorizationCodeRequest,
    *,
    sidebar: bool,
) -> str:
    now = datetime.now(UTC)
    # Retain a day of transaction metadata, not a permanently growing code table.
    db.exec(
        delete(ThirdPartyAuthorizationCodes).where(
            ThirdPartyAuthorizationCodes.expires_at < now - timedelta(days=1)
        )
    )
    code = secrets.token_urlsafe(32)
    ttl = settings.SSO_CODE_EXPIRE_SECONDS
    row = ThirdPartyAuthorizationCodes(
        tenant_id=popup.tenant_id,
        human_id=human_id,
        popup_id=popup.id,
        app_id=app.id,
        redirect_uri=app.sso_redirect_uri,
        code_challenge=body.code_challenge,
        scopes=(
            sorted({"portal:profile:read"}.intersection(app.allowed_token_scopes))
            if sidebar
            else list(app.allowed_token_scopes)
        ),
        expires_at=now + timedelta(seconds=min(ttl, 60) if sidebar else ttl),
    )
    if sidebar:
        code = _signed_code(code, row)
    # Hash the complete signed code so stripping the MAC cannot downgrade it
    # to a legacy custom-home authorization code.
    row.code_hash = code_hash(code)
    db.add(row)
    db.commit()
    logger.info(
        "SSO authorization issued: app={} popup={} human={}", app.id, popup.id, human_id
    )
    delimiter = "#" if sidebar else "?"
    return row.redirect_uri + delimiter + urlencode({"code": code, "state": body.state})


def exchange_code(
    db: Session, app: ThirdPartyApps, body: SSOExchangeRequest
) -> SSOExchangePublic:
    # PostgreSQL serializes concurrent canjes of the same code. Validate before
    # consuming so an invalid request cannot burn someone else's authorization.
    row = db.exec(
        select(ThirdPartyAuthorizationCodes)
        .where(
            ThirdPartyAuthorizationCodes.code_hash == code_hash(body.code),
            ThirdPartyAuthorizationCodes.app_id == app.id,
            ThirdPartyAuthorizationCodes.tenant_id == app.tenant_id,
        )
        .with_for_update()
    ).first()
    now = datetime.now(UTC)
    if (
        not row
        or row.consumed_at
        or row.expires_at <= now
        or row.redirect_uri != body.redirect_uri
        or not secrets.compare_digest(
            row.code_challenge, pkce_challenge(body.code_verifier)
        )
    ):
        raise HTTPException(status_code=400, detail="Invalid authorization code")
    sidebar = isinstance(body, SidebarExchangeRequest)
    if sidebar and (
        body.tenant_id != row.tenant_id
        or body.popup_id != row.popup_id
        or body.audience != _origin(row.redirect_uri)
        or not secrets.compare_digest(
            body.code, _signed_code(body.code.split(".", 1)[0], row)
        )
    ):
        raise HTTPException(status_code=400, detail="Invalid authorization code")
    human = db.get(Humans, row.human_id)
    popup = db.get(Popups, row.popup_id)
    if (
        not human
        or human.tenant_id != app.tenant_id
        or not popup
        or popup.tenant_id != app.tenant_id
    ):
        raise HTTPException(status_code=400, detail="Invalid authorization code")
    try:
        _, current_app = launch_target(
            db, popup.slug, app.tenant_id, human.id, app.id, sidebar
        )
    except HTTPException as exc:
        if exc.status_code == 500:
            raise
        raise HTTPException(
            status_code=400, detail="Invalid authorization code"
        ) from exc
    # A changed callback invalidates outstanding codes; scope reductions apply
    # immediately, but additions must not broaden an earlier authorization.
    if current_app.sso_redirect_uri != row.redirect_uri:
        raise HTTPException(status_code=400, detail="Invalid authorization code")
    scopes = sorted(
        set(row.scopes)
        & set(current_app.allowed_token_scopes)
        & set(THIRD_PARTY_TOKEN_SCOPES_MAX)
    )
    # Also cap authorizations issued by the previous deployment.
    if sidebar:
        scopes = [scope for scope in scopes if scope == "portal:profile:read"]
    pair = issue_pair(
        db,
        current_app,
        human,
        scopes,
        origin="sso",
        sidebar=sidebar,
        popup_id=popup.id,
        redirect_uri=row.redirect_uri,
    )
    row.consumed_at = now
    app.last_used_at = now
    db.add(row)
    db.add(app)
    db.commit()  # Never return the token before the consumption is committed.
    logger.info("SSO authorization exchanged: app={} human={}", app.id, human.id)
    return SSOExchangePublic(**pair.model_dump())
