import csv
import io
import uuid
from datetime import UTC, datetime, timedelta

from email_validator import EmailNotValidError, validate_email
from fastapi import HTTPException, UploadFile
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session, col, func, select

from app.api.human.models import Humans, NewsletterContact, NewsletterPrompt
from app.api.human.schemas import (
    ConsentPublic,
    ConsentUpdate,
    NewsletterPublic,
    NewsletterStatus,
    NewsletterUpdate,
    NewsletterUploadResult,
)
from app.api.tenant.models import Tenants
from app.core.config import settings
from app.core.dependencies.users import require_active_tenant
from app.core.security import TokenPayload
from app.utils.email import normalize_email
from app.utils.tabular_export import safe_tabular_cell


def consent_status(human: Humans, tenant: Tenants) -> ConsentPublic:
    version = tenant.consent_terms_version
    return ConsentPublic(
        terms_version=version,
        terms_url=tenant.consent_terms_url,
        privacy_url=tenant.consent_privacy_url,
        terms_accepted_version=human.terms_accepted_version,
        terms_accepted_at=human.terms_accepted_at,
        needs_terms=version is not None and version != human.terms_accepted_version,
    )


def _locked_human(db: Session, human_id: uuid.UUID, tenant_id: uuid.UUID) -> Humans:
    return db.exec(
        select(Humans)
        .where(Humans.id == human_id, Humans.tenant_id == tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()


def record_consent(
    db: Session,
    human_id: uuid.UUID,
    tenant: Tenants,
    data: ConsentUpdate,
) -> ConsentPublic:
    if tenant.consent_terms_version is None:
        raise HTTPException(409, detail={"code": "terms_not_configured"})
    if data.terms_version != tenant.consent_terms_version:
        raise HTTPException(409, detail={"code": "terms_version_stale"})
    human = _locked_human(db, human_id, tenant.id)
    if human.terms_accepted_version != data.terms_version:
        human.terms_accepted_version = data.terms_version
        human.terms_accepted_at = datetime.now(UTC)
    result = consent_status(human, tenant)
    db.commit()
    return result


def _ready(tenant: Tenants) -> bool:
    return (
        tenant.newsletter_opt_outs_updated_at is not None
        and tenant.newsletter_list_updated_at is not None
        and tenant.newsletter_list_updated_at >= datetime.now(UTC) - timedelta(days=14)
    )


def prompt_status(
    db: Session,
    human: Humans,
    tenant: Tenants,
    terms: ConsentPublic,
    token: TokenPayload,
) -> NewsletterPublic:
    email = normalize_email(human.email)
    key = (tenant.id, email)
    test_domain = settings.NEWSLETTER_TEST_EMAIL_DOMAIN
    _, separator, domain = email.rpartition("@")
    ask = (
        not terms.needs_terms
        and bool(tenant.newsletter_url)
        and token.issued_via == "portal"
        and not token.via_api_key
        and bool(test_domain and separator and domain == test_domain.lower())
        and normalize_email(token.verified_email) == email
        and _ready(tenant)
        and db.get(NewsletterContact, key) is None
        and db.get(NewsletterPrompt, key) is None
    )
    return NewsletterPublic(ask=ask, email=email if ask else None)


def record_prompt(
    db: Session,
    human_id: uuid.UUID,
    tenant_id: uuid.UUID,
    data: NewsletterUpdate,
    verified_email: str | None,
) -> None:
    # Shared with other answers; an exclusive list replacement waits for them.
    db.exec(
        select(Tenants)
        .where(Tenants.id == tenant_id)
        .with_for_update(read=True)
        .execution_options(populate_existing=True)
    ).one()
    require_active_tenant(db, tenant_id)
    human = _locked_human(db, human_id, tenant_id)
    email = normalize_email(human.email)
    if not email or normalize_email(verified_email) != email:
        raise HTTPException(409, detail={"code": "reauth_required"})
    now = datetime.now(UTC)
    answer = None if data.action == "seen" else data.action
    contact = db.get(NewsletterContact, (tenant_id, email)) if answer == "yes" else None
    values = {
        "answer": answer,
        "answered_at": now if answer else None,
        "subscribed_at": now if contact and contact.status == "subscribed" else None,
    }
    stmt = insert(NewsletterPrompt).values(
        tenant_id=tenant_id,
        email=email,
        seen_at=now,
        source="portal_newsletter_popup",
        **values,
    )
    if answer:
        stmt = stmt.on_conflict_do_update(
            index_elements=["tenant_id", "email"],
            set_=values,
            where=col(NewsletterPrompt.answer).is_(None),
        )
    else:
        stmt = stmt.on_conflict_do_nothing()
    db.execute(stmt)
    db.commit()


def _queue(tenant_id: uuid.UUID):
    # Both known statuses exclude the address, including prior subscribers
    # missing from the latest snapshot. Unknowns with explicit yes still queue.
    known = select(NewsletterContact.email).where(
        NewsletterContact.tenant_id == tenant_id
    )
    return select(NewsletterPrompt.email).where(
        NewsletterPrompt.tenant_id == tenant_id,
        NewsletterPrompt.answer == "yes",
        col(NewsletterPrompt.subscribed_at).is_(None),
        col(NewsletterPrompt.email).not_in(known),
    )


def queue_csv(db: Session, tenant_id: uuid.UUID) -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(["email"])
    for email in db.exec(_queue(tenant_id).order_by(NewsletterPrompt.email)):
        writer.writerow([safe_tabular_cell(email)])
    return output.getvalue()


def newsletter_status(db: Session, tenant: Tenants) -> NewsletterStatus:
    counts = dict(
        db.exec(
            select(NewsletterContact.status, func.count())
            .where(NewsletterContact.tenant_id == tenant.id)
            .group_by(NewsletterContact.status)
        ).all()
    )
    return NewsletterStatus(
        subscribers=counts.get("subscribed", 0),
        opted_out=counts.get("opted_out", 0),
        list_updated_at=tenant.newsletter_list_updated_at,
        opt_outs_updated_at=tenant.newsletter_opt_outs_updated_at,
        queued=db.exec(
            select(func.count()).select_from(_queue(tenant.id).subquery())
        ).one(),
        ready=_ready(tenant),
    )


MAX_UPLOAD_BYTES = 10 * 1024 * 1024


def _emails(file: UploadFile) -> tuple[set[str], int]:
    raw = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, detail={"code": "file_too_large"})
    invalid = HTTPException(422, detail={"code": "invalid_csv"})
    if b"\x00" in raw:
        raise invalid
    try:
        rows = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        header = [field.strip().lower() for field in next(rows, [])]
        if header.count("email") != 1:
            raise invalid
        index = header.index("email")
        emails = set()
        skipped = 0
        for row in rows:
            if not row:
                skipped += 1
                continue
            if len(row) != len(header):
                raise invalid
            email = normalize_email(row[index])
            try:
                validate_email(email, check_deliverability=False)
            except EmailNotValidError:
                skipped += 1
                continue
            emails.add(email)
        return emails, skipped
    except (csv.Error, UnicodeDecodeError):
        raise invalid from None


def upload(
    db: Session, tenant_id: uuid.UUID, file: UploadFile, *, subscribers: bool
) -> NewsletterUploadResult:
    emails, skipped = _emails(file)
    if subscribers and not emails:
        raise HTTPException(422, detail={"code": "empty_subscribers"})
    tenant = db.exec(
        select(Tenants)
        .where(Tenants.id == tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).one()
    require_active_tenant(db, tenant_id)
    now = datetime.now(UTC)
    params = {
        "tenant": tenant_id,
        "emails": list(emails),
        "now": now,
        "status": "subscribed" if subscribers else "opted_out",
    }
    # One array parameter avoids PostgreSQL's bind limit on large lists.
    db.execute(
        text("""
        INSERT INTO newsletter_contacts (tenant_id, email, status, updated_at)
        SELECT :tenant, unnest(CAST(:emails AS text[])), :status, :now
        ON CONFLICT (tenant_id, email) DO UPDATE
        SET status = excluded.status, updated_at = excluded.updated_at
    """),
        params,
    )
    if subscribers:
        tenant.newsletter_list_updated_at = now
        db.execute(
            text("""
            UPDATE newsletter_contacts SET status = 'opted_out', updated_at = :now
            WHERE tenant_id = :tenant AND status = 'subscribed'
              AND email NOT IN (SELECT unnest(CAST(:emails AS text[])))
        """),
            params,
        )
        db.execute(
            text("""
            UPDATE newsletter_prompts SET subscribed_at = :now
            WHERE tenant_id = :tenant AND answer = 'yes' AND subscribed_at IS NULL
              AND email IN (SELECT unnest(CAST(:emails AS text[])))
        """),
            params,
        )
    else:
        tenant.newsletter_opt_outs_updated_at = now
    result = newsletter_status(db, tenant)
    db.commit()
    return NewsletterUploadResult(**result.model_dump(), skipped=skipped)
