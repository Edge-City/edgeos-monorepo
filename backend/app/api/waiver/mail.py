"""Waiver emails point to an authenticated, tenant-specific portal page."""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote

from loguru import logger

from app.api.email_template.schemas import EmailTemplateType
from app.api.tenant.models import Tenants
from app.api.tenant.utils import get_portal_url
from app.services.email.service import get_email_service
from app.services.email.templates import render_default_subject

if TYPE_CHECKING:
    from sqlmodel import Session

    from app.api.popup.models import Popups


async def send_waiver_email(
    db: Session, popup: Popups, *, email: str, confirmation: bool
) -> bool:
    template_type = (
        EmailTemplateType.WAIVER_SIGNED
        if confirmation
        else EmailTemplateType.WAIVER_REMINDER
    )
    try:
        tenant = db.get(Tenants, popup.tenant_id)
        if tenant is None:
            return False
        portal_base = get_portal_url(tenant).rstrip("/")
        popup_slug = quote(popup.slug, safe="")
        context = {
            "tenant_name": tenant.name,
            "popup_name": popup.name,
            "waivers_url": f"{portal_base}/portal/{popup_slug}/waivers",
        }
        email_service = get_email_service()
        html, custom_subject = email_service.render_with_fallback(
            template_type, context, tenant_id=tenant.id, db_session=db
        )
        # Waiver audit events belong to the caller. Do not duplicate recipient
        # addresses and raw SMTP errors in the general transactional email log.
        return await email_service.send_email(
            to=email,
            subject=custom_subject or render_default_subject(template_type, context),
            html_content=html,
            from_address=tenant.sender_email,
            from_name=tenant.sender_name,
            tenant_id=tenant.id,
            db_session=db,
        )
    except Exception as exc:
        logger.warning("Waiver email failed ({})", type(exc).__name__)
        return False
