import csv
import io
import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlmodel import Session, func, select

from app.api.human.models import Humans
from app.api.human.schemas import ConsentPublic, ConsentUpdate, UpdatesOptIn
from app.api.tenant.models import Tenants
from app.services.subscriber_lookup import SubscriberLookup
from app.utils.email import normalize_email
from app.utils.tabular_export import safe_tabular_cell


def consent_status(
    human: Humans, tenant: Tenants, lookup: SubscriberLookup
) -> ConsentPublic:
    version = tenant.consent_terms_version
    email = normalize_email(human.email)
    choice = UpdatesOptIn.NOT_ASKED
    if human.updates_opt_in_email == email and human.updates_opt_in is not None:
        choice = human.updates_opt_in
    asked = choice != UpdatesOptIn.NOT_ASKED
    return ConsentPublic(
        terms_version=version,
        terms_url=tenant.consent_terms_url,
        terms_accepted_version=human.terms_accepted_version,
        terms_accepted_at=human.terms_accepted_at,
        updates_opt_in=choice,
        updates_opt_in_at=human.updates_opt_in_at if asked else None,
        updates_opt_in_source=human.updates_opt_in_source if asked else None,
        needs_terms=version is not None and version != human.terms_accepted_version,
        ask_updates=not asked and lookup.is_subscribed(human.tenant_id, email) is not True,
    )


def record_consent(
    db: Session,
    human_id: uuid.UUID,
    tenant: Tenants,
    data: ConsentUpdate,
    lookup: SubscriberLookup,
    verified_email: str | None,
) -> ConsentPublic:
    if tenant.consent_terms_version is None:
        raise HTTPException(409, detail={"code": "terms_not_configured"})
    if data.terms_version != tenant.consent_terms_version:
        raise HTTPException(409, detail={"code": "terms_version_stale"})

    human = db.exec(
        select(Humans)
        .where(Humans.id == human_id, Humans.tenant_id == tenant.id)
        .with_for_update()
    ).one()
    now = datetime.now(UTC)
    if data.updates_opt_in is not None:
        email = normalize_email(human.email)
        if verified_email is None or verified_email != email:
            raise HTTPException(409, detail={"code": "reauth_required"})
        choice = UpdatesOptIn.YES if data.updates_opt_in else UpdatesOptIn.NO
        if len(email) > 255:
            raise HTTPException(422, detail={"code": "email_too_long"})
        if human.updates_opt_in != choice or human.updates_opt_in_email != email:
            human.updates_opt_in_email = email
            human.updates_opt_in = choice
            human.updates_opt_in_at = now
            human.updates_opt_in_source = "portal_terms_prompt"
    if human.terms_accepted_version != data.terms_version:
        human.terms_accepted_version = data.terms_version
        human.terms_accepted_at = now
    result = consent_status(human, tenant, lookup)
    db.commit()
    return result


def updates_csv(db: Session, tenant_id: uuid.UUID) -> str:
    columns = (
        Humans.email,
        Humans.first_name,
        Humans.last_name,
        Humans.updates_opt_in_at,
        Humans.updates_opt_in_source,
        Humans.terms_accepted_version,
        Humans.terms_accepted_at,
    )
    rows = db.exec(
        select(*columns)
        .where(
            Humans.tenant_id == tenant_id,
            Humans.updates_opt_in == UpdatesOptIn.YES,
            Humans.updates_opt_in_email == func.lower(func.trim(Humans.email)),
        )
        .order_by(Humans.email)
    )
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(rows.keys())
    for row in rows:
        writer.writerow(
            safe_tabular_cell(v.astimezone(UTC) if isinstance(v, datetime) else v)
            for v in row
        )
    return output.getvalue()
