from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from itertools import islice
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import and_, case, literal, or_
from sqlalchemy.dialects.postgresql import aggregate_order_by, array_agg
from sqlmodel import Session, col, func, select

from app.api.application.models import Applications
from app.api.attendee.crud import attendees_crud
from app.api.attendee.models import AttendeeProducts, Attendees
from app.api.attendee_category.models import AttendeeCategories
from app.api.popup.models import Popups
from app.api.product.models import Products
from app.api.product.schemas import CATEGORY_TICKET
from app.api.waiver.coverage import (
    PublicationPolicy,
    flag_evidence,
    publication_policy,
    resolve_coverage,
)
from app.api.waiver.evidence import (
    canonical_sha256,
    normalize_signature,
    seal_execution,
    seal_publication,
    verify_execution,
    verify_membership,
)
from app.api.waiver.http import waiver_conflict
from app.api.waiver.models import (
    WaiverAuditEvent,
    WaiverSignature,
    WaiverSignatureParticipant,
    WaiverTemplate,
    WaiverTemplateVersion,
)
from app.api.waiver.schemas import (
    WaiverAttendeeStatus,
    WaiverDoorStatus,
    WaiverInPersonAttendee,
    WaiverInPersonReason,
    WaiverKioskAttendee,
    WaiverMark,
    WaiverOutdatedReason,
    WaiverParticipantRole,
    WaiverPortalAttendee,
    WaiverPortalSign,
    WaiverPortalStatus,
    WaiverRoster,
    WaiverRosterEntry,
    WaiverRosterSearch,
    WaiverSettings,
    WaiverSign,
    WaiverSource,
    WaiverStatus,
    WaiverTemplateWrite,
    WaiverVersionContent,
    WaiverVersionPublic,
    WaiverVersionSummary,
)


@dataclass(frozen=True, slots=True)
class WaiverActor:
    human_id: UUID | None = None
    user_id: UUID | None = None
    ip: str | None = None
    user_agent: str | None = None


def audit(
    db: Session,
    popup: Popups,
    actor: WaiverActor,
    entity_type: str,
    entity_id: UUID,
    event: str,
    **metadata: str,
) -> WaiverAuditEvent:
    entry = WaiverAuditEvent(
        tenant_id=popup.tenant_id,
        popup_id=popup.id,
        entity_type=entity_type,
        entity_id=entity_id,
        event=event,
        actor_human_id=actor.human_id,
        actor_user_id=actor.user_id,
        ip=actor.ip,
        event_metadata=metadata,
    )
    db.add(entry)
    return entry


def limit_actor(
    db: Session,
    popup: Popups,
    actor: WaiverActor,
    *,
    purpose: str,
    events: tuple[str, ...],
    limit: int,
) -> None:
    """Serialize rate checks across API workers; count committed outcomes."""
    # Tenant audit rows are append-only. Additional rows can only increase
    # this count; no audit field supplies signing authority or an exemption.
    if actor.human_id is not None:
        actor_column, actor_id = WaiverAuditEvent.actor_human_id, actor.human_id
    else:
        actor_column, actor_id = WaiverAuditEvent.actor_user_id, actor.user_id
    acquired = db.exec(
        select(
            func.pg_try_advisory_xact_lock(
                func.hashtextextended(
                    f"waiver:{popup.tenant_id}:{popup.id}:{purpose}:{actor_id}", 0
                )
            )
        )
    ).one()
    if (
        not acquired
        or db.exec(
            select(func.count())
            .select_from(WaiverAuditEvent)
            .where(
                WaiverAuditEvent.tenant_id == popup.tenant_id,
                WaiverAuditEvent.popup_id == popup.id,
                actor_column == actor_id,
                col(WaiverAuditEvent.event).in_(events),
                WaiverAuditEvent.created_at <= datetime.max.replace(tzinfo=UTC),
                WaiverAuditEvent.created_at >= datetime.now(UTC) - timedelta(minutes=1),
            )
        ).one()
        >= limit
    ):
        raise HTTPException(
            429,
            "Too many waiver requests. Try again shortly.",
            headers={"Retry-After": "60"},
        )


def get_popup(
    db: Session,
    tenant_id: UUID,
    *,
    popup_id: UUID | None = None,
    slug: str | None = None,
    enabled: bool = True,
    lock: bool = False,
) -> Popups:
    query = select(Popups).where(
        Popups.tenant_id == tenant_id,
        Popups.id == popup_id if popup_id is not None else Popups.slug == slug,
    )
    if enabled:
        query = query.where(col(Popups.waivers_enabled).is_(True))
    if lock:
        # Signers can proceed concurrently but the flag cannot change until commit.
        query = query.with_for_update(read=True)
    popup = db.exec(query).one_or_none()
    if popup is None:
        raise HTTPException(404, "Popup not found.")
    return popup


def get_template(
    db: Session, popup: Popups, *, lock: bool = False, shared: bool = False
) -> WaiverTemplate | None:
    query = select(WaiverTemplate).where(
        WaiverTemplate.tenant_id == popup.tenant_id, WaiverTemplate.popup_id == popup.id
    )
    if lock or shared:
        query = query.with_for_update(read=shared)
    return db.exec(query).one_or_none()


def require_template(
    db: Session, popup: Popups, *, lock: bool = False
) -> WaiverTemplate:
    template = get_template(db, popup, lock=lock)
    if template is None:
        raise HTTPException(404, "Waiver template not found.")
    return template


def set_draft(template: WaiverTemplate, body: WaiverTemplateWrite) -> None:
    template.title = body.content.title
    template.draft_content = body.content.model_dump(mode="json")
    template.majority_age = body.settings.majority_age
    template.require_child_signature = body.settings.require_child_signature
    template.photo_consent_enabled = body.settings.photo_consent_enabled


def make_template(popup: Popups, body: WaiverTemplateWrite) -> WaiverTemplate:
    template = WaiverTemplate(tenant_id=popup.tenant_id, popup_id=popup.id)
    set_draft(template, body)
    return template


def get_version(db: Session, popup: Popups, version_id: UUID) -> WaiverTemplateVersion:
    version = db.exec(
        select(WaiverTemplateVersion).where(
            WaiverTemplateVersion.id == version_id,
            WaiverTemplateVersion.tenant_id == popup.tenant_id,
            WaiverTemplateVersion.popup_id == popup.id,
        )
    ).one_or_none()
    if version is None:
        raise HTTPException(404, "Waiver version not found.")
    return version


def current_version(db: Session, popup: Popups) -> WaiverTemplateVersion | None:
    return publication_policy(db, popup.tenant_id, popup.id).current


def require_verifiable_cutoff(policy: PublicationPolicy) -> None:
    if policy.boundary.unverifiable:
        raise waiver_conflict(
            "evidence_unverifiable",
            "Waiver signing is unavailable. Ask staff for help.",
        )


def current_version_summary(db: Session, popup: Popups) -> WaiverVersionSummary | None:
    version = current_version(db, popup)
    return WaiverVersionSummary.model_validate(version) if version is not None else None


def _draft_snapshot(template: WaiverTemplate) -> dict:
    return WaiverVersionContent(
        **template.draft_content,
        settings=WaiverSettings.model_validate(template, from_attributes=True),
    ).model_dump(mode="json")


def draft_sha256(template: WaiverTemplate) -> str:
    return canonical_sha256(_draft_snapshot(template))


def publish(
    db: Session,
    popup: Popups,
    actor: WaiverActor,
    *,
    expected_draft_sha256: str,
    requires_resign: bool,
) -> WaiverTemplateVersion:
    template = require_template(db, popup, lock=True)
    content = _draft_snapshot(template)
    digest = canonical_sha256(content)
    if digest != expected_draft_sha256:
        raise waiver_conflict(
            "draft_changed", "The draft changed. Reload it before publishing."
        )
    policy = publication_policy(db, popup.tenant_id, popup.id)
    latest, previous = policy.latest, policy.current
    if previous is not None and previous.content_sha256 == digest:
        if requires_resign:
            raise waiver_conflict(
                "resign_unchanged",
                "Change the waiver before requiring everyone to sign again.",
            )
        return previous

    published_at = datetime.now(UTC)
    if latest is not None:
        published_at = max(
            published_at, latest.published_at + timedelta(microseconds=1)
        )
    version = WaiverTemplateVersion(
        tenant_id=popup.tenant_id,
        popup_id=popup.id,
        template_id=template.id,
        version_number=latest.version_number + 1 if latest is not None else 1,
        content=content,
        content_sha256=digest,
        published_by=actor.user_id,
        published_at=published_at,
        requires_resign=requires_resign,
    )
    try:
        seal_publication(version)
    except RuntimeError as exc:
        raise HTTPException(503, "Waiver publication is unavailable.") from exc
    db.add(version)
    db.flush()
    audit(db, popup, actor, "version", version.id, "publish", content_sha256=digest)
    return version


def _required_admission(tenant_id: UUID, popup_id: UUID):
    return (
        select(AttendeeProducts.id)
        .join(Products, col(AttendeeProducts.product_id) == col(Products.id))
        .where(
            AttendeeProducts.attendee_id == Attendees.id,
            AttendeeProducts.tenant_id == tenant_id,
            col(AttendeeProducts.revoked_at).is_(None),
            Products.tenant_id == tenant_id,
            Products.popup_id == popup_id,
            col(Products.is_active).is_(True),
            Products.category == CATEGORY_TICKET,
        )
        .exists()
        .label("required")
    )


def _status_rows(tenant_id: UUID, popup_id: UUID):
    return select(
        col(Attendees.id).label("attendee_id"), _required_admission(tenant_id, popup_id)
    ).where(Attendees.tenant_id == tenant_id, Attendees.popup_id == popup_id)


def _attendee_result(db: Session, tenant_id: UUID, popup_id: UUID, row, *, policy=None):
    coverage = resolve_coverage(
        db, tenant_id, popup_id, attendee_ids=[row.attendee_id], policy=policy
    )
    return WaiverAttendeeStatus(
        attendee_id=row.attendee_id,
        status=coverage.status(row.attendee_id),
        required=row.required,
    )


def attendee_status(
    db: Session,
    popup: Popups,
    attendee_id: UUID,
    *,
    policy: PublicationPolicy | None = None,
) -> WaiverAttendeeStatus:
    row = db.exec(
        _status_rows(popup.tenant_id, popup.id).where(Attendees.id == attendee_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Attendee not found.")
    return _attendee_result(db, popup.tenant_id, popup.id, row, policy=policy)


def _with_category(query, popup: Popups):
    return query.outerjoin(
        AttendeeCategories,
        and_(
            col(Attendees.category_id) == col(AttendeeCategories.id),
            AttendeeCategories.tenant_id == popup.tenant_id,
            AttendeeCategories.popup_id == popup.id,
        ),
    )


def _staff_attendee_query(db: Session, popup: Popups):
    version = current_version(db, popup)
    majority_age = literal(
        version.content["settings"]["majority_age"] if version else None
    )
    today = datetime.now(UTC).date()
    dob = col(Attendees.waiver_authority_dob)
    age = func.date_part("year", func.age(today, dob))
    is_minor = case((and_(dob <= today, age <= 125), age < majority_age)).label(
        "is_minor"
    )
    query = _status_rows(popup.tenant_id, popup.id).add_columns(
        col(Attendees.name),
        col(AttendeeCategories.key).label("category"),
        is_minor,
        or_(
            col(AttendeeCategories.key).is_not_distinct_from("kid"),
            is_minor.is_not(False),
        ).label("staff_review_required"),
    )
    return _with_category(query, popup)


def door_status(db: Session, popup: Popups, attendee_id: UUID) -> WaiverDoorStatus:
    row = db.exec(
        _staff_attendee_query(db, popup).where(Attendees.id == attendee_id)
    ).one_or_none()
    if row is None:
        raise HTTPException(404, "Attendee not found.")
    status = _attendee_result(db, popup.tenant_id, popup.id, row).status
    fields = dict(row._mapping)
    fields.update(
        status=status,
        staff_review_required=row.staff_review_required
        or status == WaiverStatus.UNVERIFIABLE,
    )
    return WaiverDoorStatus(**fields)


def search_kiosk_attendees(
    db: Session, popup: Popups, *, search: str, limit: int
) -> list[WaiverKioskAttendee]:
    candidates = (
        _staff_attendee_query(db, popup)
        .where(
            col(Attendees.name).icontains(search, autoescape=True),
            _required_admission(popup.tenant_id, popup.id),
        )
        .subquery()
    )
    order = (func.lower(candidates.c.name), candidates.c.attendee_id)
    ids = db.exec(select(candidates.c.attendee_id).order_by(*order)).all()
    coverage = resolve_coverage(db, popup.tenant_id, popup.id, attendee_ids=ids)
    eligible = (WaiverStatus.MISSING, WaiverStatus.OUTDATED)
    page = list(islice((id_ for id_ in ids if coverage.status(id_) in eligible), limit))
    if not page:
        return []
    rows = db.exec(
        select(*candidates.c).where(candidates.c.attendee_id.in_(page)).order_by(*order)
    )
    return [
        WaiverKioskAttendee(
            attendee_id=row.attendee_id,
            name=row.name,
            category=row.category,
            status=coverage.status(row.attendee_id),
            staff_review_required=row.staff_review_required,
        )
        for row in rows
    ]


def scan_status(
    db: Session, tenant_id: UUID, popup_id: UUID, attendee_id: UUID
) -> WaiverAttendeeStatus | None:
    row = db.exec(
        _status_rows(tenant_id, popup_id)
        .join(Popups, col(Attendees.popup_id) == col(Popups.id))
        .where(
            Attendees.id == attendee_id,
            Popups.tenant_id == tenant_id,
            col(Popups.waivers_enabled).is_(True),
        )
    ).one_or_none()
    if row is None:
        return None
    policy = publication_policy(db, tenant_id, popup_id)
    # A broken publication still needs staff review; an empty history does not.
    if policy.latest is None:
        return None
    return _attendee_result(db, tenant_id, popup_id, row, policy=policy)


def reminder_timestamp(popup: Popups):
    # Only a maximum of valid timestamps is used. A tenant append can
    # extend cooldown but cannot remove an existing successful send.
    return (
        select(func.max(WaiverAuditEvent.created_at))
        .where(
            WaiverAuditEvent.tenant_id == popup.tenant_id,
            WaiverAuditEvent.popup_id == popup.id,
            WaiverAuditEvent.entity_type == "attendee",
            WaiverAuditEvent.entity_id == Attendees.id,
            WaiverAuditEvent.event == "reminder_sent",
            WaiverAuditEvent.created_at >= datetime.min.replace(tzinfo=UTC),
            WaiverAuditEvent.created_at <= datetime.max.replace(tzinfo=UTC),
        )
        .scalar_subquery()
    )


def roster(
    db: Session,
    popup: Popups,
    body: WaiverRosterSearch,
    *,
    evidence_db: Session,
) -> WaiverRoster:
    # The viewer's tenant session cannot read evidence. The service verification
    # queries are separately scoped to this tenant/popup and return only status.
    state = body.status
    required = body.required
    search = body.search
    category = body.category
    is_minor = body.is_minor
    attendees = _staff_attendee_query(db, popup).add_columns(
        col(Attendees.email),
        reminder_timestamp(popup).label("last_reminded_at"),
    )
    if search:
        attendees = attendees.where(
            or_(
                col(Attendees.name).icontains(search, autoescape=True),
                col(Attendees.email).icontains(search, autoescape=True),
            )
        )
    if required is not None:
        attendees = attendees.where(
            _required_admission(popup.tenant_id, popup.id).is_(required)
        )
    rows = attendees.subquery()
    query = select(*rows.c)
    if category is not None:
        query = query.where(rows.c.category == category)
    if is_minor is not None:
        query = query.where(rows.c.is_minor.is_(is_minor))
    candidates = query.subquery()
    order = (func.lower(candidates.c.name), candidates.c.attendee_id)
    if state is not None:
        restricted = (
            search
            or required is not None
            or category is not None
            or is_minor is not None
        )
        coverage = resolve_coverage(
            evidence_db,
            popup.tenant_id,
            popup.id,
            candidates=select(candidates.c.attendee_id) if restricted else None,
        )
        # Aggregate visible IDs in roster order, but return only the requested
        # slice. Count and page share one tenant snapshot and one UUID bind;
        # expensive per-attendee details are read only for the selected page.
        ordered_ids = array_agg(aggregate_order_by(candidates.c.attendee_id, *order))
        total, page_ids = db.exec(
            select(
                func.count(), ordered_ids[body.offset + 1 : body.offset + body.limit]
            )
            .select_from(candidates)
            .where(coverage.filter(candidates.c.attendee_id, state))
        ).one()
        page = (
            db.exec(
                select(*candidates.c)
                .where(candidates.c.attendee_id.in_(page_ids))
                .order_by(*order)
            ).all()
            if page_ids
            else []
        )
    else:
        total = db.exec(select(func.count()).select_from(candidates)).one()
        page = db.exec(
            select(*candidates.c).order_by(*order).offset(body.offset).limit(body.limit)
        ).all()
        coverage = resolve_coverage(
            evidence_db,
            popup.tenant_id,
            popup.id,
            attendee_ids=[row.attendee_id for row in page],
        )
    return WaiverRoster(
        results=[
            WaiverRosterEntry(**row._mapping, status=coverage.status(row.attendee_id))
            for row in page
        ],
        total=total,
    )


def check_in_waiver_statuses(
    db: Session, popup: Popups, selectable_attendee_ids: set[UUID]
) -> list[WaiverStatus]:
    """Report coverage only for required people with a selectable check-in unit."""
    if not selectable_attendee_ids:
        return []
    required_ids = db.exec(
        select(Attendees.id).where(
            Attendees.tenant_id == popup.tenant_id,
            Attendees.popup_id == popup.id,
            col(Attendees.id).in_(selectable_attendee_ids),
            _required_admission(popup.tenant_id, popup.id),
        )
    ).all()
    if not required_ids:
        return []
    policy = publication_policy(db, popup.tenant_id, popup.id)
    if policy.current is None:
        return []
    coverage = resolve_coverage(
        db, popup.tenant_id, popup.id, attendee_ids=required_ids, policy=policy
    )
    # No need to disclose which ticketholder owns which waiver status.
    return sorted(coverage.status(attendee_id) for attendee_id in required_ids)


def _affiliations(query, popup: Popups):
    return _with_category(
        query.outerjoin(
            Applications,
            and_(
                col(Attendees.application_id) == col(Applications.id),
                Applications.tenant_id == popup.tenant_id,
                Applications.popup_id == popup.id,
            ),
        ),
        popup,
    )


def _own_kid_application(human_id: UUID):
    return and_(
        Applications.human_id == human_id,
        col(Applications.sales_flow_id) == col(AttendeeCategories.sales_flow_id),
        AttendeeCategories.key == "kid",
    )


def age_on(dob: date, today: date) -> int:
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _portal_role(
    *,
    human_id: UUID,
    attendee_human_id: UUID | None,
    manager_id: UUID | None,
    own_kid_application: bool | None,
    category: str | None,
    dob: date | None,
    today: date,
    majority_age: int,
) -> WaiverParticipantRole | None:
    age = age_on(dob, today) if dob is not None else None
    if age is not None and not 0 <= age <= 125:
        return None
    if attendee_human_id is not None:
        if (
            attendee_human_id == human_id
            and category != "kid"
            and (age is None or age >= majority_age)
        ):
            return WaiverParticipantRole.SELF
        return None
    if (
        category == "kid"
        and age is not None
        and age < majority_age
        and (manager_id == human_id or own_kid_application)
    ):
        return WaiverParticipantRole.MINOR
    return None


def portal_status(
    db: Session, popup: Popups, human_id: UUID, policy: PublicationPolicy
) -> WaiverPortalStatus:
    version = policy.current
    settings = (
        WaiverVersionContent.model_validate(version.content).settings
        if version is not None
        else WaiverSettings()
    )
    own_kid = _own_kid_application(human_id)
    visible_ids = attendees_crud.human_accessible_attendee_ids(
        human_id, popup.id, popup.tenant_id
    )
    visible = col(Attendees.id).in_(select(visible_ids.c.id))
    in_person_scope = and_(
        visible,
        or_(
            Attendees.managed_by_human_id == human_id, Applications.human_id == human_id
        ),
    )
    query = _status_rows(popup.tenant_id, popup.id).add_columns(
        col(Attendees.name),
        col(Attendees.human_id),
        col(Attendees.managed_by_human_id),
        col(Attendees.waiver_authority_dob),
        col(AttendeeCategories.key),
        own_kid.label("own_kid"),
        in_person_scope.label("in_person_scope"),
    )
    rows = db.exec(
        _affiliations(query, popup)
        .where(or_(Attendees.human_id == human_id, own_kid, in_person_scope))
        .order_by(func.lower(Attendees.name), Attendees.id)
    ).all()
    coverage = resolve_coverage(
        db,
        popup.tenant_id,
        popup.id,
        attendee_ids=[row.attendee_id for row in rows],
        policy=policy,
    )
    attendees = []
    in_person_attendees = []
    today = datetime.now(UTC).date()
    for row in rows:
        status = coverage.status(row.attendee_id)
        role = _portal_role(
            human_id=human_id,
            attendee_human_id=row.human_id,
            manager_id=row.managed_by_human_id,
            own_kid_application=row.own_kid,
            category=row.key,
            dob=row.waiver_authority_dob,
            today=today,
            majority_age=settings.majority_age,
        )
        if role is None:
            if not row.required or not row.in_person_scope:
                continue
            if status in (
                WaiverStatus.MISSING,
                WaiverStatus.OUTDATED,
                WaiverStatus.UNVERIFIABLE,
            ):
                reason = _in_person_reason(
                    row.human_id,
                    row.key,
                    row.waiver_authority_dob,
                    today,
                    settings.majority_age,
                )
                if reason is not None:
                    in_person_attendees.append(
                        WaiverInPersonAttendee(
                            name=row.name,
                            reason=WaiverInPersonReason.STAFF_REVIEW
                            if status == WaiverStatus.UNVERIFIABLE
                            else reason,
                        )
                    )
            continue
        outdated_reason = None
        if status == WaiverStatus.OUTDATED:
            outdated_reason = WaiverOutdatedReason.REQUIRES_RESIGN
        attendees.append(
            WaiverPortalAttendee(
                attendee_id=row.attendee_id,
                name=row.name,
                role=role,
                status=status,
                required=row.required,
                dob_known=row.waiver_authority_dob is not None,
                outdated_reason=outdated_reason,
            )
        )
    return WaiverPortalStatus(
        version=WaiverVersionPublic.model_validate(version) if version else None,
        attendees=attendees,
        in_person_attendees=in_person_attendees,
    )


def _in_person_reason(
    linked_human_id: UUID | None,
    category: str | None,
    dob: date | None,
    today: date,
    majority_age: int,
) -> WaiverInPersonReason | None:
    if linked_human_id is None:
        return WaiverInPersonReason.UNKNOWN_BASIS
    age = age_on(dob, today) if dob is not None else None
    if category == "kid" or (age is not None and 0 <= age < majority_age):
        return WaiverInPersonReason.LINKED_MINOR
    if age is not None and not majority_age <= age <= 125:
        return WaiverInPersonReason.UNKNOWN_BASIS
    # A linked adult can sign in their own portal, not through this human.
    return None


def _normalize_mark(mark: WaiverMark) -> tuple[str, str]:
    try:
        return normalize_signature(mark.kind.value, mark.data)
    except ValueError as exc:
        raise HTTPException(
            422, "Enter a name or provide a valid PNG signature."
        ) from exc


def _submission_digest(
    db: Session,
    popup: Popups,
    actor: WaiverActor,
    body: WaiverSign | WaiverPortalSign,
    kiosk_grant_id: UUID | None,
) -> str:
    request = body.model_dump(mode="json")
    request["participants"].sort(key=lambda participant: participant["attendee_id"])
    missing_dobs = [
        participant.attendee_id
        for participant in body.participants
        if participant.date_of_birth is None
    ]
    if missing_dobs:
        known_dobs = {
            str(attendee_id): dob.isoformat()
            for attendee_id, dob in db.exec(
                select(Attendees.id, Attendees.waiver_authority_dob).where(
                    Attendees.tenant_id == popup.tenant_id,
                    Attendees.popup_id == popup.id,
                    col(Attendees.id).in_(missing_dobs),
                )
            )
            if dob is not None
        }
        # Omitted and explicitly supplied matching DOBs deduplicate.
        for participant in request["participants"]:
            if participant["date_of_birth"] is None:
                participant["date_of_birth"] = known_dobs.get(
                    participant["attendee_id"]
                )
    return canonical_sha256(
        {
            "format": "edgeos-waiver-submission-v1",
            "tenant": str(popup.tenant_id),
            "popup": str(popup.id),
            "human": str(actor.human_id) if actor.human_id else None,
            "staff": str(actor.user_id) if actor.user_id else None,
            **({"grant": str(kiosk_grant_id)} if kiosk_grant_id is not None else {}),
            "request": request,
        }
    )


def _submitted_signature(
    db: Session, popup: Popups, digest: str
) -> WaiverSignature | None:
    return db.exec(
        select(WaiverSignature)
        .where(
            WaiverSignature.tenant_id == popup.tenant_id,
            WaiverSignature.popup_id == popup.id,
            WaiverSignature.submission_sha256 == digest,
            col(WaiverSignature.void_hmac).is_(None),
        )
        .with_for_update(read=True)
    ).one_or_none()


class WaiverDOBMismatch(HTTPException):
    def __init__(self) -> None:
        super().__init__(422, "Enter the attendee's correct date of birth.")


def sign(
    db: Session,
    popup: Popups,
    actor: WaiverActor,
    body: WaiverSign | WaiverPortalSign,
    *,
    signer_email: str | None = None,
    kiosk_attendee_id: UUID | None = None,
    kiosk_grant_id: UUID | None = None,
) -> tuple[WaiverSignature, bool]:
    kiosk = kiosk_grant_id is not None
    if kiosk and (
        len(body.participants) != 1
        or body.participants[0].attendee_id != kiosk_attendee_id
    ):
        raise HTTPException(422, "Sign for the selected attendee only.")
    get_template(db, popup, shared=True)
    policy = publication_policy(db, popup.tenant_id, popup.id)
    require_verifiable_cutoff(policy)
    version = policy.current
    if (
        version is None
        or version.id != body.version_id
        or version.content_sha256 != body.content_sha256
    ):
        raise waiver_conflict(
            "version_changed", "The waiver changed. Reload it before signing."
        )
    submission = _submission_digest(db, popup, actor, body, kiosk_grant_id)
    content = WaiverVersionContent.model_validate(version.content)
    if set(body.acknowledgments) != {
        item.id for item in content.required_acknowledgments
    } or not all(body.acknowledgments.values()):
        raise HTTPException(422, "Accept all required acknowledgments.")
    attendee_ids = [item.attendee_id for item in body.participants]
    own_kid = (
        _own_kid_application(actor.human_id) if actor.human_id is not None else None
    )
    query = select(Attendees, col(AttendeeCategories.key))
    if own_kid is not None:
        query = query.add_columns(own_kid)
    rows = {
        row[0].id: row
        for row in db.exec(
            _affiliations(query, popup)
            .where(
                Attendees.tenant_id == popup.tenant_id,
                Attendees.popup_id == popup.id,
                col(Attendees.id).in_(attendee_ids),
            )
            .order_by(Attendees.id)
            .with_for_update(of=Attendees)
        )
    }
    if len(rows) != len(attendee_ids):
        raise HTTPException(404, "Attendee not found.")
    coverage = resolve_coverage(
        db, popup.tenant_id, popup.id, attendee_ids=attendee_ids, policy=policy
    )
    if not coverage.unverifiable.isdisjoint(attendee_ids):
        raise waiver_conflict(
            "evidence_unverifiable", "This waiver needs staff review."
        )
    # Exact retries and overlapping new requests take the same ordered locks.
    previous = _submitted_signature(db, popup, submission)
    if previous is not None:
        covered = signature_participants(db, previous)
        if (
            previous.version_id == version.id
            and previous.content_sha256 == version.content_sha256
            and previous.source
            == (WaiverSource.KIOSK if kiosk else WaiverSource.PORTAL)
            and previous.signer_user_id == actor.user_id
            and previous.signer_human_id == actor.human_id
            and {p.attendee_id for p in covered} == set(attendee_ids)
            and verify_execution(previous, covered)
        ):
            return previous, False
        raise waiver_conflict(
            "evidence_unverifiable", "This waiver submission could not be verified."
        )

    signature_id = uuid4()
    now = datetime.now(UTC)
    settings = content.settings
    participants = []
    for item in body.participants:
        row = rows[item.attendee_id]
        attendee, category = row[:2]
        frozen_dob = attendee.waiver_authority_dob
        if kiosk:
            dob = item.date_of_birth
            assert dob is not None
            age = age_on(dob, now.date())
            if not 0 <= age <= 125 or (frozen_dob is not None and dob != frozen_dob):
                raise WaiverDOBMismatch()
            role = (
                WaiverParticipantRole.MINOR
                if age < settings.majority_age
                else WaiverParticipantRole.SELF
            )
            if role is WaiverParticipantRole.SELF and category == "kid":
                raise HTTPException(403, "A guardian must sign for this attendee.")
        else:
            assert actor.human_id is not None
            role = _portal_role(
                human_id=actor.human_id,
                attendee_human_id=attendee.human_id,
                manager_id=attendee.managed_by_human_id,
                own_kid_application=row[2],
                category=category,
                dob=frozen_dob,
                today=now.date(),
                majority_age=settings.majority_age,
            )
            if role is None:
                raise HTTPException(403, "You cannot sign for this attendee.")
            dob = item.date_of_birth or frozen_dob
            if dob is None:
                raise HTTPException(422, "Enter the attendee's correct date of birth.")
            age = age_on(dob, now.date())
            if role is WaiverParticipantRole.SELF and age < settings.majority_age:
                raise HTTPException(403, "You cannot sign for this attendee.")
            if not 0 <= age <= 125 or (frozen_dob is not None and dob != frozen_dob):
                raise WaiverDOBMismatch()
        if settings.photo_consent_enabled != (item.photo_consent is not None):
            raise HTTPException(
                422, "Provide a photo consent choice only when requested."
            )
        if (
            role is WaiverParticipantRole.MINOR
            and settings.require_child_signature
            and item.child_signature is None
        ):
            raise HTTPException(422, "A child signature is required.")
        if role is WaiverParticipantRole.SELF and item.child_signature is not None:
            raise HTTPException(422, "Only minors can have a child signature.")
        child_data, child_hash = (
            _normalize_mark(item.child_signature)
            if item.child_signature
            else (None, None)
        )
        participants.append(
            WaiverSignatureParticipant(
                tenant_id=popup.tenant_id,
                popup_id=popup.id,
                signature_id=signature_id,
                attendee_id=attendee.id,
                role=role.value,
                legal_name=item.legal_name,
                date_of_birth=dob,
                age_at_signing=age,
                photo_consent=item.photo_consent,
                child_signature_kind=item.child_signature.kind.value
                if item.child_signature
                else None,
                child_signature_data=child_data,
                child_signature_sha256=child_hash,
            )
        )
    if not coverage.signed.isdisjoint(attendee_ids) or not coverage.legacy.isdisjoint(
        attendee_ids
    ):
        raise waiver_conflict("already_signed", "This waiver is already signed.")
    limit_actor(
        db, popup, actor, purpose="sign", events=("sign", "kiosk_sign"), limit=12
    )
    has_minors = any(item.role == WaiverParticipantRole.MINOR for item in participants)
    if has_minors and (body.guardian_name is None or body.guardian_phone is None):
        raise HTTPException(422, "Enter the guardian's name and phone number.")
    if has_minors and not body.guardian_attestation:
        raise HTTPException(
            422, "Confirm that you have authority to sign for the minors listed."
        )
    if not has_minors and (
        body.guardian_name is not None
        or body.guardian_phone is not None
        or body.guardian_attestation
    ):
        raise HTTPException(422, "Guardian details are only for minor attendees.")
    mark, mark_hash = _normalize_mark(body.signature)
    signature = WaiverSignature(
        id=signature_id,
        tenant_id=popup.tenant_id,
        popup_id=popup.id,
        version_id=version.id,
        content_sha256=version.content_sha256,
        source=WaiverSource.KIOSK.value if kiosk else WaiverSource.PORTAL.value,
        signer_human_id=actor.human_id,
        signer_user_id=actor.user_id,
        signer_legal_name=body.signer_legal_name,
        signer_email=signer_email,
        guardian_name=body.guardian_name,
        guardian_phone=body.guardian_phone,
        guardian_attestation=body.guardian_attestation,
        esign_consent_at=now,
        acknowledgments=body.acknowledgments,
        ip=actor.ip,
        user_agent=actor.user_agent,
        signature_kind=body.signature.kind.value,
        signature_data=mark,
        signature_sha256=mark_hash,
        record_digest="",
        record_hmac="",
        hmac_key_id="",
        submission_sha256=submission,
        created_at=now,
    )
    try:
        seal_execution(signature, participants)
    except RuntimeError as exc:
        raise HTTPException(503, "Waiver signing is unavailable.") from exc
    db.add(signature)
    db.flush()
    db.add_all(participants)
    audit(
        db,
        popup,
        actor,
        "signature",
        signature.id,
        "kiosk_sign" if kiosk else "sign",
        version_id=str(version.id),
    )
    return signature, True


def signature_participants(
    db: Session, signature: WaiverSignature
) -> list[WaiverSignatureParticipant]:
    query = select(WaiverSignatureParticipant).where(
        WaiverSignatureParticipant.tenant_id == signature.tenant_id,
        WaiverSignatureParticipant.popup_id == signature.popup_id,
        WaiverSignatureParticipant.signature_id == signature.id,
    )
    members = (
        set(signature.sealed_attendee_ids) if verify_membership(signature) else None
    )
    participants = []
    for participant in db.exec(query.order_by(WaiverSignatureParticipant.attendee_id)):
        if members is None or participant.attendee_id in members:
            participants.append(participant)
        else:
            flag_evidence("unsealed_participant_ignored", signature.id)
    return participants
