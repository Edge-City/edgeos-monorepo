import asyncio
import csv
import io
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from hmac import compare_digest
from itertools import islice
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from loguru import logger
from python_multipart.exceptions import MultipartParseError
from sqlalchemy import or_
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlmodel import Session, col, select
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from app.api.attendee.models import Attendees
from app.api.popup.models import Popups
from app.api.shared.enums import UserRole
from app.api.waiver import crud, legacy
from app.api.waiver.coverage import (
    PublicationPolicy,
    effective_void,
    flag_evidence,
    publication_is_verified,
    publication_policy,
    published_versions,
)
from app.api.waiver.crud import WaiverActor
from app.api.waiver.documents import create_pdf
from app.api.waiver.evidence import (
    archive_hmac,
    seal_void,
    verify_execution,
    verify_membership,
)
from app.api.waiver.http import WaiverRoute, waiver_conflict
from app.api.waiver.kiosk import router as kiosk_router
from app.api.waiver.mail import send_waiver_email
from app.api.waiver.models import (
    WaiverSignature,
    WaiverSignatureParticipant,
    WaiverTemplate,
    WaiverTemplateVersion,
)
from app.api.waiver.schemas import (
    WaiverEvidenceState,
    WaiverParticipantDetail,
    WaiverPopupConfig,
    WaiverPortalSign,
    WaiverPortalStatus,
    WaiverPublish,
    WaiverReminderOutcome,
    WaiverReminderResult,
    WaiverRoster,
    WaiverRosterExport,
    WaiverRosterSearch,
    WaiverSign,
    WaiverSignatureDetail,
    WaiverSignatureSummary,
    WaiverStatus,
    WaiverTemplatePublic,
    WaiverTemplateWrite,
    WaiverVersionPublic,
    WaiverVoid,
)
from app.api.waiver.smartwaiver import ARCHIVE_LIMIT, CSV_LIMIT, FILE_LIMIT
from app.core.dependencies.users import (
    CurrentAdmin,
    CurrentHuman,
    CurrentOperatorJwtOnly,
    CurrentUser,
    HumanTenantSession,
    SessionDep,
    TenantSession,
    get_admin_jwt_only,
    needs,
    require_active_tenant,
)
from app.core.security import TokenPayload, get_token_payload
from app.services.storage import get_waiver_storage
from app.utils.tabular_export import safe_tabular_cell

router = APIRouter(prefix="/waivers", tags=["waivers"], route_class=WaiverRoute)
portal = APIRouter(
    prefix="/my", dependencies=[needs("portal:*")], route_class=WaiverRoute
)
admin_only = [Depends(get_admin_jwt_only)]
PDF_LIMIT = 24 * 1024 * 1024
REMINDER_COOLDOWN = timedelta(hours=24)
PageLimit = Annotated[int, Query(ge=1, le=200)]
PageOffset = Annotated[int, Query(ge=0)]


def _staff_tenant_id(
    user: CurrentUser,
    token: Annotated[TokenPayload, Depends(get_token_payload)],
    x_tenant_id: Annotated[UUID | None, Header(alias="X-Tenant-Id")] = None,
) -> UUID:
    if token.via_api_key:
        raise HTTPException(403, "A staff session is required.")
    if user.role == UserRole.SUPERADMIN:
        if x_tenant_id is None:
            raise HTTPException(400, "Select an organization.")
        return x_tenant_id
    if user.tenant_id is None:
        raise HTTPException(403, "An organization is required.")
    return user.tenant_id


StaffTenantID = Annotated[UUID, Depends(_staff_tenant_id)]


def _allow_staff_read(user: CurrentUser) -> None:
    if user.role not in (
        UserRole.VIEWER,
        UserRole.OPERATOR,
        UserRole.ADMIN,
        UserRole.SUPERADMIN,
    ):
        raise HTTPException(403, "Viewer access is required.")


def _actor(
    request: Request, *, human_id: UUID | None = None, user_id: UUID | None = None
) -> WaiverActor:
    return WaiverActor(
        human_id=human_id,
        user_id=user_id,
        ip=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent", "").replace("\x00", "")[:1024]
        or None,
    )


def _evidence_state(
    db: Session,
    signature: WaiverSignature,
    participants: list[WaiverSignatureParticipant] | None = None,
    *,
    policy: PublicationPolicy | None = None,
) -> WaiverEvidenceState:
    if effective_void(signature):
        return WaiverEvidenceState.VOIDED
    if signature.void_hmac is None:
        if policy is None:
            policy = publication_policy(db, signature.tenant_id, signature.popup_id)
        version = policy.versions.get(signature.version_id)
        boundary = policy.boundary
        if (
            not boundary.unverifiable
            and version is not None
            and version[1] == signature.content_sha256
            and verify_execution(
                signature,
                crud.signature_participants(db, signature)
                if participants is None
                else participants,
            )
        ):
            if (
                boundary.version_number is not None
                and version[0] < boundary.version_number
            ):
                return WaiverEvidenceState.SUPERSEDED
            return WaiverEvidenceState.VALID
    flag_evidence("execution_unverifiable", signature.id)
    return WaiverEvidenceState.UNVERIFIABLE


def _summary(
    signature: WaiverSignature, evidence_state: WaiverEvidenceState
) -> WaiverSignatureSummary:
    return WaiverSignatureSummary(
        id=signature.id,
        popup_id=signature.popup_id,
        version_id=signature.version_id,
        created_at=signature.created_at,
        evidence_state=evidence_state,
        voided_at=(
            signature.voided_at
            if evidence_state == WaiverEvidenceState.VOIDED
            else None
        ),
        pdf_ready=signature.pdf_archive_hmac is not None,
    )


def _find_signature(
    db: Session,
    tenant_id: UUID,
    signature_id: UUID,
    *,
    popup_id: UUID | None = None,
    human_id: UUID | None = None,
    lock: bool = False,
) -> WaiverSignature:
    query = select(WaiverSignature).where(
        WaiverSignature.tenant_id == tenant_id, WaiverSignature.id == signature_id
    )
    if popup_id is not None:
        query = query.where(WaiverSignature.popup_id == popup_id)
    if human_id is not None:
        query = query.where(WaiverSignature.signer_human_id == human_id)
    if lock:
        query = query.with_for_update(key_share=True)
    signature = db.exec(query).one_or_none()
    if signature is None:
        raise HTTPException(404, "Waiver signature not found.")
    return signature


def _pdf_bytes(db: Session, popup: Popups, signature: WaiverSignature) -> bytes:
    """Caller holds the execution lock and commits PDF metadata on success."""
    participants = crud.signature_participants(db, signature)
    if not verify_execution(signature, participants):
        raise HTTPException(503, "The signed waiver could not be verified.")
    storage = get_waiver_storage()
    if storage is None:
        raise HTTPException(503, "Waiver PDF storage is unavailable.")
    if signature.pdf_object_key is not None:
        key = signature.pdf_object_key
        digest = signature.pdf_sha256
        if (
            not digest
            or not signature.pdf_archive_hmac
            or not compare_digest(
                archive_hmac(signature, key, digest), signature.pdf_archive_hmac
            )
        ):
            raise HTTPException(503, "The signed PDF could not be verified.")
        pdf = storage.download_bytes(key, max_bytes=PDF_LIMIT)
        if not compare_digest(sha256(pdf).hexdigest(), digest):
            raise HTTPException(503, "The signed PDF could not be verified.")
        return pdf
    if signature.pdf_sha256 is not None or signature.pdf_archive_hmac is not None:
        raise HTTPException(503, "The signed PDF could not be verified.")

    version = crud.get_version(db, popup, signature.version_id)
    if (
        version.content_sha256 != signature.content_sha256
        or not publication_is_verified(version)
    ):
        raise HTTPException(503, "The published waiver could not be verified.")
    pdf = create_pdf(version, signature, participants)
    if len(pdf) > PDF_LIMIT:
        raise HTTPException(503, "The signed PDF is too large to archive.")
    digest = sha256(pdf).hexdigest()
    key = f"private/waivers/{popup.tenant_id}/{popup.id}/{signature.id}/{digest}.pdf"
    storage.upload_bytes(key, pdf, "application/pdf")
    signature.pdf_object_key = key
    signature.pdf_sha256 = digest
    signature.pdf_archive_hmac = archive_hmac(signature, key, digest)
    return pdf


def _commit_signature(
    db: Session,
    popup: Popups,
    actor: WaiverActor,
    body: WaiverSign | WaiverPortalSign,
    *,
    email: str | None = None,
    kiosk_attendee_id: UUID | None = None,
    kiosk_grant_id: UUID | None = None,
    before_commit: Callable[[WaiverSignature], None] | None = None,
) -> tuple[WaiverSignatureSummary, bool]:
    signature, created = crud.sign(
        db,
        popup,
        actor,
        body,
        signer_email=email,
        kiosk_attendee_id=kiosk_attendee_id,
        kiosk_grant_id=kiosk_grant_id,
    )
    result = _summary(
        signature,
        WaiverEvidenceState.VALID if created else _evidence_state(db, signature),
    )
    tenant_id = popup.tenant_id
    if before_commit is not None:
        before_commit(signature)
    db.commit()
    if not created:
        return result, False
    # Rendering/storage is deliberately separate from the signature transaction.
    # A later authorized GET retries when no archive digest was ever committed.
    try:
        locked = _find_signature(
            db, tenant_id, result.id, popup_id=result.popup_id, lock=True
        )
        _pdf_bytes(db, popup, locked)
        db.commit()
        result.pdf_ready = True
    except Exception as exc:
        db.rollback()
        logger.warning(
            "Waiver archive deferred: {} ({})", result.id, type(exc).__name__
        )
    return result, True


def _download_pdf(
    db: Session, popup: Popups, signature: WaiverSignature, actor: WaiverActor
) -> StreamingResponse:
    signature_id = signature.id
    try:
        pdf = _pdf_bytes(db, popup, signature)
        crud.audit(db, popup, actor, "signature", signature_id, "pdf_download")
        db.commit()
    except HTTPException:
        raise
    except Exception as exc:
        db.rollback()
        logger.warning(
            "Waiver archive unavailable: {} ({})", signature_id, type(exc).__name__
        )
        raise HTTPException(
            503, "The signed PDF is unavailable. Try again later."
        ) from exc
    return StreamingResponse(
        iter((pdf,)),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="waiver-{signature_id}.pdf"',
            "Content-Length": str(len(pdf)),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


@portal.get("")
def list_my_waiver_signatures(
    db: HumanTenantSession,
    human: CurrentHuman,
    popup_id: UUID | None = None,
    limit: PageLimit = 50,
    offset: PageOffset = 0,
) -> list[WaiverSignatureSummary]:
    query = (
        select(WaiverSignature)
        .join(Popups, col(WaiverSignature.popup_id) == col(Popups.id))
        .where(
            WaiverSignature.tenant_id == human.tenant_id,
            WaiverSignature.signer_human_id == human.id,
            Popups.tenant_id == human.tenant_id,
            col(Popups.waivers_enabled).is_(True),
        )
    )
    if popup_id is not None:
        crud.get_popup(db, human.tenant_id, popup_id=popup_id)
        query = query.where(WaiverSignature.popup_id == popup_id)
    rows = db.exec(
        query.order_by(col(WaiverSignature.created_at).desc(), WaiverSignature.id)
        .offset(offset)
        .limit(limit)
    )
    return [_summary(row, _evidence_state(db, row)) for row in rows]


@portal.get(
    "/signatures/{signature_id}/pdf",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "application/pdf": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
def download_my_waiver_pdf(
    signature_id: UUID, request: Request, db: SessionDep, human: CurrentHuman
) -> StreamingResponse:
    signature = _find_signature(
        db, human.tenant_id, signature_id, human_id=human.id, lock=True
    )
    popup = crud.get_popup(db, human.tenant_id, popup_id=signature.popup_id)
    return _download_pdf(db, popup, signature, _actor(request, human_id=human.id))


@portal.get("/{popup_slug}")
def get_my_waiver_status(
    popup_slug: str, db: HumanTenantSession, human: CurrentHuman
) -> WaiverPortalStatus:
    popup = crud.get_popup(db, human.tenant_id, slug=popup_slug)
    policy = publication_policy(db, human.tenant_id, popup.id)
    return crud.portal_status(db, popup, human.id, policy)


def _sign_portal(
    db: Session,
    slug: str,
    tenant_id: UUID,
    actor: WaiverActor,
    body: WaiverPortalSign,
    email: str,
) -> tuple[WaiverSignatureSummary, bool]:
    popup = crud.get_popup(db, tenant_id, slug=slug, lock=True)
    return _commit_signature(db, popup, actor, body, email=email)


@portal.post("/{popup_slug}/sign", status_code=201)
async def sign_my_waiver(
    popup_slug: str,
    body: WaiverPortalSign,
    request: Request,
    db: SessionDep,
    human: CurrentHuman,
) -> WaiverSignatureSummary:
    tenant_id, human_id, email = human.tenant_id, human.id, human.email
    result, created = await run_in_threadpool(
        _sign_portal,
        db,
        popup_slug,
        tenant_id,
        _actor(request, human_id=human_id),
        body,
        email,
    )
    if created:
        await _confirm_signature(
            db.get_bind().engine,
            tenant_id,
            result,
            WaiverActor(human_id=human_id),
            email,
        )
    return result


async def _confirm_signature(
    engine: Engine,
    tenant_id: UUID,
    result: WaiverSignatureSummary,
    actor: WaiverActor,
    email: str | None,
) -> None:
    # Kiosk delivery runs after the response, outside the request session.
    try:
        with Session(engine) as db:
            popup = crud.get_popup(
                db, tenant_id, popup_id=result.popup_id, enabled=False
            )
            outcome = "no_email"
            if email:
                delivered = await _deliver_waiver_notice(
                    db, popup, email=email, confirmation=True
                )
                outcome = "sent" if delivered else "failed"
            crud.audit(
                db,
                popup,
                actor,
                "signature",
                result.id,
                "confirmation_delivery",
                outcome=outcome,
            )
            db.commit()
    except Exception as exc:
        logger.warning("Waiver confirmation unavailable ({})", type(exc).__name__)


async def _deliver_waiver_notice(
    db: Session, popup: Popups, *, email: str, confirmation: bool
) -> bool:
    try:
        return await send_waiver_email(
            db, popup, email=email, confirmation=confirmation
        )
    except Exception as exc:
        logger.warning("Waiver email unavailable ({})", type(exc).__name__)
        return False


router.include_router(portal)
router.include_router(kiosk_router)


def _template_response(
    db: Session, popup: Popups, template: WaiverTemplate
) -> WaiverTemplatePublic:
    version = crud.current_version(db, popup)
    return WaiverTemplatePublic.model_validate(
        template.model_dump()
        | {
            "draft_sha256": crud.draft_sha256(template),
            "current_published_version_id": version.id if version else None,
        }
    )


@router.post("/{popup_id}/template", status_code=201, dependencies=admin_only)
def create_waiver_template(
    popup_id: UUID,
    body: WaiverTemplateWrite,
    request: Request,
    db: SessionDep,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
) -> WaiverTemplatePublic:
    require_active_tenant(db, tenant_id)
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    template = crud.make_template(popup, body)
    db.add(template)
    try:
        result = _template_response(db, popup, template)
        crud.audit(
            db,
            popup,
            _actor(request, user_id=user.id),
            "template",
            template.id,
            "draft_create",
            draft_sha256=result.draft_sha256,
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":
            raise waiver_conflict(
                "draft_changed", "This popup already has a waiver template."
            ) from exc
        raise
    return result


@router.get("/{popup_id}/template", dependencies=[Depends(_allow_staff_read)])
def read_waiver_template(
    popup_id: UUID, db: TenantSession, tenant_id: StaffTenantID
) -> WaiverTemplatePublic:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    return _template_response(db, popup, crud.require_template(db, popup))


@router.put("/{popup_id}/template", dependencies=admin_only)
def update_waiver_template(
    popup_id: UUID,
    body: WaiverTemplateWrite,
    request: Request,
    db: SessionDep,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
) -> WaiverTemplatePublic:
    require_active_tenant(db, tenant_id)
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    template = crud.require_template(db, popup, lock=True)
    crud.set_draft(template, body)
    result = _template_response(db, popup, template)
    crud.audit(
        db,
        popup,
        _actor(request, user_id=user.id),
        "template",
        template.id,
        "draft_edit",
        draft_sha256=result.draft_sha256,
    )
    db.commit()
    return result


@router.delete("/{popup_id}/template", status_code=204, dependencies=admin_only)
def delete_waiver_template(
    popup_id: UUID,
    request: Request,
    db: SessionDep,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
) -> Response:
    require_active_tenant(db, tenant_id)
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    template = crud.require_template(db, popup, lock=True)
    if db.exec(
        select(
            select(WaiverTemplateVersion.id)
            .where(
                WaiverTemplateVersion.template_id == template.id,
                WaiverTemplateVersion.tenant_id == tenant_id,
                WaiverTemplateVersion.popup_id == popup_id,
            )
            .exists()
        )
    ).one():
        raise waiver_conflict(
            "draft_changed", "A published waiver template cannot be deleted."
        )
    crud.audit(
        db,
        popup,
        _actor(request, user_id=user.id),
        "template",
        template.id,
        "draft_delete",
    )
    db.delete(template)
    db.commit()
    return Response(status_code=204)


@router.post("/{popup_id}/template/publish", dependencies=admin_only)
def publish_waiver_version(
    popup_id: UUID,
    body: WaiverPublish,
    request: Request,
    db: SessionDep,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
) -> WaiverVersionPublic:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    version = crud.publish(
        db,
        popup,
        _actor(request, user_id=user.id),
        expected_draft_sha256=body.expected_draft_sha256,
        requires_resign=body.requires_resign,
    )
    result = WaiverVersionPublic.model_validate(version)
    db.commit()
    return result


@router.get("/{popup_id}/template/versions", dependencies=[Depends(_allow_staff_read)])
def list_waiver_versions(
    popup_id: UUID,
    db: TenantSession,
    tenant_id: StaffTenantID,
    limit: PageLimit = 25,
    offset: PageOffset = 0,
) -> list[WaiverVersionPublic]:
    crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    versions = (
        WaiverVersionPublic.model_validate(version)
        for version in db.exec(published_versions(tenant_id, popup_id))
        if publication_is_verified(version)
    )
    return list(islice(versions, offset, offset + limit))


@router.get("/{popup_id}/config", dependencies=[Depends(_allow_staff_read)])
def get_waiver_config(
    popup_id: UUID, db: TenantSession, tenant_id: StaffTenantID
) -> WaiverPopupConfig:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    return WaiverPopupConfig(
        waivers_enabled=popup.waivers_enabled,
        published_version=crud.current_version_summary(db, popup),
    )


@router.post("/{popup_id}/roster/search", dependencies=[Depends(_allow_staff_read)])
def search_waiver_roster(
    popup_id: UUID,
    body: WaiverRosterSearch,
    db: TenantSession,
    tenant_id: StaffTenantID,
    evidence_db: SessionDep,
) -> WaiverRoster:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id)
    return crud.roster(db, popup, body, evidence_db=evidence_db)


@router.post(
    "/{popup_id}/roster.csv",
    dependencies=[Depends(_allow_staff_read)],
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def export_waiver_roster(
    popup_id: UUID,
    body: WaiverRosterExport,
    db: TenantSession,
    tenant_id: StaffTenantID,
    user: CurrentUser,
    audit_db: SessionDep,
) -> Response:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id)
    page = crud.roster(db, popup, body, evidence_db=audit_db)
    # The viewer's tenant session is read-only. The authorized, scoped export
    # writes one redacted event through the service session.
    crud.audit(
        audit_db,
        popup,
        WaiverActor(user_id=user.id),
        "popup",
        popup.id,
        "roster_export",
        row_count=str(len(page.results)),
    )
    audit_db.commit()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        (
            "attendee_id",
            "name",
            "email",
            "status",
            "required",
            "last_reminded_at",
            "category",
            "is_minor",
        )
    )
    for row in page.results:
        writer.writerow(
            (
                row.attendee_id,
                safe_tabular_cell(row.name, spreadsheet=True),
                safe_tabular_cell(row.email, spreadsheet=True),
                row.status.value,
                row.required,
                row.last_reminded_at.isoformat() if row.last_reminded_at else "",
                safe_tabular_cell(row.category, spreadsheet=True),
                row.is_minor if row.is_minor is not None else "",
            )
        )
    return Response(
        output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="waiver-roster.csv"',
            "Cache-Control": "private, no-store",
            "X-Total-Count": str(page.total),
        },
    )


@router.get("/{popup_id}/attendees/{attendee_id}/signatures")
def list_attendee_waiver_signatures(
    popup_id: UUID,
    attendee_id: UUID,
    db: TenantSession,
    tenant_id: StaffTenantID,
    _: CurrentOperatorJwtOnly,
    limit: PageLimit = 50,
    offset: PageOffset = 0,
) -> list[WaiverSignatureSummary]:
    crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    policy = publication_policy(db, tenant_id, popup_id)
    participant_exists = (
        select(WaiverSignatureParticipant.id)
        .where(
            WaiverSignatureParticipant.tenant_id == tenant_id,
            WaiverSignatureParticipant.popup_id == popup_id,
            WaiverSignatureParticipant.signature_id == WaiverSignature.id,
            WaiverSignatureParticipant.attendee_id == attendee_id,
        )
        .exists()
    )
    members = col(WaiverSignature.sealed_attendee_ids)
    rows = db.exec(
        select(WaiverSignature)
        .where(
            WaiverSignature.tenant_id == tenant_id,
            WaiverSignature.popup_id == popup_id,
            or_(members.contains([attendee_id]), participant_exists),
        )
        .order_by(col(WaiverSignature.created_at).desc(), WaiverSignature.id)
        .execution_options(yield_per=128)
    )
    relevant = (
        row
        for row in rows
        if attendee_id in row.sealed_attendee_ids or not verify_membership(row)
    )
    return [
        _summary(row, _evidence_state(db, row, policy=policy))
        for row in islice(relevant, offset, offset + limit)
    ]


@router.get("/{popup_id}/signatures/{signature_id}")
def get_waiver_signature(
    popup_id: UUID,
    signature_id: UUID,
    db: TenantSession,
    tenant_id: StaffTenantID,
    user: CurrentOperatorJwtOnly,
) -> WaiverSignatureDetail:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    signature = _find_signature(db, tenant_id, signature_id, popup_id=popup_id)
    participants = crud.signature_participants(db, signature)
    state = _evidence_state(db, signature, participants)
    fields = signature.model_dump(
        include=set(WaiverSignatureDetail.model_fields)
        - {"evidence_state", "pdf_ready", "participants"}
    )
    if state != WaiverEvidenceState.VOIDED:
        fields.update(voided_at=None, void_reason=None)
    result = WaiverSignatureDetail(
        **fields,
        evidence_state=state,
        pdf_ready=signature.pdf_archive_hmac is not None,
        participants=[
            WaiverParticipantDetail.model_validate(row) for row in participants
        ],
    )
    crud.audit(
        db,
        popup,
        WaiverActor(user_id=user.id),
        "signature",
        signature_id,
        "signature_read",
    )
    db.commit()
    return result


@router.get(
    "/{popup_id}/signatures/{signature_id}/pdf",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "application/pdf": {"schema": {"type": "string", "format": "binary"}}
            }
        }
    },
)
def download_waiver_pdf(
    popup_id: UUID,
    signature_id: UUID,
    request: Request,
    db: SessionDep,
    tenant_id: StaffTenantID,
    user: CurrentOperatorJwtOnly,
) -> StreamingResponse:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    signature = _find_signature(
        db, tenant_id, signature_id, popup_id=popup_id, lock=True
    )
    return _download_pdf(db, popup, signature, _actor(request, user_id=user.id))


@router.post("/{popup_id}/signatures/{signature_id}/void", dependencies=admin_only)
def void_waiver_signature(
    popup_id: UUID,
    signature_id: UUID,
    body: WaiverVoid,
    request: Request,
    db: SessionDep,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
) -> WaiverSignatureSummary:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    signature = _find_signature(
        db, tenant_id, signature_id, popup_id=popup_id, lock=True
    )
    if signature.void_hmac is not None:
        if effective_void(signature):
            raise waiver_conflict("review_changed", "This waiver is already void.")
        raise waiver_conflict(
            "evidence_unverifiable", "The waiver void could not be verified."
        )
    try:
        seal_void(signature, body.reason, user.id, datetime.now(UTC))
    except RuntimeError as exc:
        raise HTTPException(503, "Waiver voiding is unavailable.") from exc
    crud.audit(
        db,
        popup,
        _actor(request, user_id=user.id),
        "signature",
        signature.id,
        "void",
    )
    result = _summary(signature, WaiverEvidenceState.VOIDED)
    db.commit()
    return result


@router.post("/{popup_id}/attendees/{attendee_id}/remind")
async def remind_waiver_attendee(
    popup_id: UUID,
    attendee_id: UUID,
    db: SessionDep,
    tenant_id: StaffTenantID,
    user: CurrentOperatorJwtOnly,
) -> WaiverReminderOutcome:
    require_active_tenant(db, tenant_id)
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, lock=True)
    crud.get_template(db, popup, shared=True)
    policy = publication_policy(db, tenant_id, popup_id)
    crud.require_verifiable_cutoff(policy)
    if policy.current is None:
        raise waiver_conflict(
            "version_changed", "Publish a waiver before sending reminders."
        )
    # Serialize sends for this attendee. EmailService uses a separate delivery-log transaction.
    locked_attendee = (
        select(Attendees)
        .where(
            Attendees.tenant_id == tenant_id,
            Attendees.popup_id == popup_id,
            Attendees.id == attendee_id,
        )
        .with_for_update()
    )
    recipient = (await run_in_threadpool(db.exec, locked_attendee)).one_or_none()
    if recipient is None:
        raise HTTPException(404, "Attendee not found.")
    status = crud.attendee_status(db, popup, attendee_id, policy=policy)
    last = db.exec(
        select(crud.reminder_timestamp(popup))
        .select_from(Attendees)
        .where(Attendees.id == attendee_id)
    ).one()
    if not status.required or status.status not in (
        WaiverStatus.MISSING,
        WaiverStatus.OUTDATED,
    ):
        result = WaiverReminderResult.NOT_REQUIRED
    elif not recipient.email:
        result = WaiverReminderResult.NO_EMAIL
    elif last is not None and datetime.now(UTC) - last < REMINDER_COOLDOWN:
        result = WaiverReminderResult.RECENTLY_SENT
    else:
        actor = WaiverActor(user_id=user.id)
        crud.limit_actor(
            db,
            popup,
            actor,
            purpose="remind",
            events=("reminder_sent", "reminder_failed"),
            limit=20,
        )
        sent = await _deliver_waiver_notice(
            db, popup, email=recipient.email, confirmation=False
        )
        record = crud.audit(
            db,
            popup,
            actor,
            "attendee",
            attendee_id,
            "reminder_sent" if sent else "reminder_failed",
            outcome="sent" if sent else "failed",
        )
        if sent:
            last = record.created_at
        db.commit()
        result = WaiverReminderResult.SENT if sent else WaiverReminderResult.NOT_SENT
    return WaiverReminderOutcome(
        attendee_id=attendee_id, result=result, last_reminded_at=last
    )


_IMPORT_UPLOAD_SECONDS = 180


def _authorize_import(
    db: Session, write_db: Session, tenant_id: UUID, popup_id: UUID
) -> Popups:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    # Release both the tenant lookup and the JWT dependency's transaction.
    # The write session starts a fresh transaction only after PDF validation.
    db.expunge(popup)
    db.rollback()
    write_db.rollback()
    return popup


class _ImportBodyTooLarge(MultiPartException):
    pass


async def _legacy_upload_stream(request: Request) -> AsyncIterator[bytes]:
    remaining = ARCHIVE_LIMIT + CSV_LIMIT + 4 * 1024 * 1024
    async for chunk in request.stream():
        remaining -= len(chunk)
        if remaining < 0:
            raise _ImportBodyTooLarge("Upload is too large.")
        yield chunk


@router.post(
    "/{popup_id}/legacy/import",
    dependencies=admin_only,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "multipart/form-data": {
                    "schema": {
                        "type": "object",
                        "required": ["participant_csv"],
                        "properties": {
                            "participant_csv": {"type": "string", "format": "binary"},
                            "pdfs": {
                                "type": "array",
                                "items": {"type": "string", "format": "binary"},
                            },
                            "pdf_zip": {"type": "string", "format": "binary"},
                        },
                    },
                },
            },
        },
    },
)
async def import_legacy_waivers(
    popup_id: UUID,
    request: Request,
    db: TenantSession,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
    write_db: SessionDep,
    dry_run: bool = False,
) -> legacy.LegacyImportReport:
    actor = _actor(request, user_id=user.id)
    popup = await run_in_threadpool(
        _authorize_import, db, write_db, tenant_id, popup_id
    )
    content_type = request.headers.get("content-type", "").partition(";")[0]
    if content_type.strip().lower() != "multipart/form-data":
        raise HTTPException(415, "Upload the CSV and PDFs as multipart form data.")
    parser = MultiPartParser(
        request.headers,
        _legacy_upload_stream(request),
        max_files=FILE_LIMIT + 1,
        max_fields=0,
    )
    try:
        async with asyncio.timeout(_IMPORT_UPLOAD_SECONDS):
            form = await parser.parse()
    except TimeoutError:
        for file in parser._files_to_close_on_error:
            file.close()
        raise HTTPException(408, "The waiver upload timed out.") from None
    except _ImportBodyTooLarge as exc:
        raise HTTPException(413, exc.message) from None
    except (MultiPartException, MultipartParseError, ClientDisconnect):
        # Starlette closes its temporary files only on MultiPartException.
        for file in parser._files_to_close_on_error:
            file.close()
        raise HTTPException(422, "Invalid multipart upload.") from None
    try:
        csv_files = form.getlist("participant_csv")
        archives = form.getlist("pdf_zip")
        if (
            len(csv_files) != 1
            or len(archives) > 1
            or set(form) - {"participant_csv", "pdf_zip", "pdfs"}
        ):
            raise HTTPException(422, "Upload one Participant CSV and optional PDFs.")
        csv_file = csv_files[0]
        archive = archives[0] if archives else None
        assert isinstance(csv_file, UploadFile)
        assert archive is None or isinstance(archive, UploadFile)
        files = [
            (file.filename or "", file.file)
            for file in form.getlist("pdfs")
            if isinstance(file, UploadFile)
        ]
        return await run_in_threadpool(
            legacy.import_smartwaiver,
            write_db,
            popup,
            actor,
            csv_file.file,
            files,
            archive.file if archive else None,
            dry_run=dry_run,
        )
    except SQLAlchemyError:
        # Driver errors can include the full bound participant JSON.
        raise HTTPException(503, "The waiver database is unavailable.") from None
    finally:
        await form.close()


@router.get("/{popup_id}/legacy", dependencies=admin_only)
def get_legacy_waivers(
    popup_id: UUID,
    db: TenantSession,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
    status: legacy.LegacyState | None = None,
    pending_only: bool = False,
    source_waiver_id: Annotated[str | None, Query(max_length=128)] = None,
    attendee_id: UUID | None = None,
    has_pdf: bool | None = None,
    limit: PageLimit = 100,
    offset: PageOffset = 0,
) -> legacy.LegacyRecords:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    return legacy.list_records(
        db,
        popup,
        WaiverActor(user_id=user.id),
        status=status,
        source_waiver_id=source_waiver_id,
        pending_only=pending_only,
        attendee_id=attendee_id,
        has_pdf=has_pdf,
        limit=limit,
        offset=offset,
    )


@router.post("/{popup_id}/legacy/attendees/search", dependencies=admin_only)
def search_legacy_attendees(
    popup_id: UUID,
    body: legacy.LegacyAttendeeSearch,
    db: TenantSession,
    tenant_id: StaffTenantID,
) -> list[legacy.LegacyAttendeeResult]:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    return legacy.search_attendees(db, popup, body)


@router.post("/{popup_id}/legacy/{record_id}/confirm", dependencies=admin_only)
def confirm_legacy_waiver(
    popup_id: UUID,
    record_id: UUID,
    body: legacy.LegacyMatch,
    request: Request,
    db: TenantSession,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
    write_db: SessionDep,
) -> legacy.LegacyWaiverPublic:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    return legacy.review_match(
        write_db,
        popup,
        _actor(request, user_id=user.id),
        record_id,
        "confirm",
        body.attendee_id,
    )


@router.post("/{popup_id}/legacy/{record_id}/reject", dependencies=admin_only)
def reject_legacy_waiver(
    popup_id: UUID,
    record_id: UUID,
    body: legacy.LegacyReject,
    request: Request,
    db: TenantSession,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
    write_db: SessionDep,
) -> legacy.LegacyWaiverPublic:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    return legacy.review_match(
        write_db,
        popup,
        _actor(request, user_id=user.id),
        record_id,
        "reject",
        expected=body,
        rejection_reason=body.reason,
    )


@router.post("/{popup_id}/legacy/{record_id}/match", dependencies=admin_only)
def match_legacy_waiver(
    popup_id: UUID,
    record_id: UUID,
    body: legacy.LegacyManualMatch,
    request: Request,
    db: TenantSession,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
    write_db: SessionDep,
) -> legacy.LegacyWaiverPublic:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    return legacy.review_match(
        write_db,
        popup,
        _actor(request, user_id=user.id),
        record_id,
        "match",
        body.attendee_id,
        expected=body,
    )


@router.post("/{popup_id}/legacy/{record_id}/coverage", dependencies=admin_only)
def verify_legacy_waiver_coverage(
    popup_id: UUID,
    record_id: UUID,
    body: legacy.LegacyApproval,
    request: Request,
    db: TenantSession,
    tenant_id: StaffTenantID,
    user: CurrentAdmin,
    write_db: SessionDep,
) -> legacy.LegacyWaiverPublic:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    return legacy.verify_legacy_coverage(
        write_db, popup, record_id, _actor(request, user_id=user.id), body
    )


@router.get(
    "/{popup_id}/legacy/{record_id}/pdf",
    response_class=StreamingResponse,
    responses={
        200: {
            "content": {
                "application/octet-stream": {
                    "schema": {"type": "string", "format": "binary"}
                }
            }
        }
    },
)
def download_legacy_waiver_pdf(
    popup_id: UUID,
    record_id: UUID,
    request: Request,
    db: TenantSession,
    tenant_id: StaffTenantID,
    user: CurrentOperatorJwtOnly,
) -> StreamingResponse:
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    pdf = legacy.download_original(
        db, popup, _actor(request, user_id=user.id), record_id
    )
    return StreamingResponse(
        iter((pdf,)),
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="legacy-waiver-{record_id}.pdf"',
            "Content-Length": str(len(pdf)),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
