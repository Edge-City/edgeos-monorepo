import hmac
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from hashlib import sha256
from tempfile import TemporaryFile
from typing import BinaryIO, Literal, get_args
from uuid import UUID

from fastapi import HTTPException
from loguru import logger
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import and_, text
from sqlmodel import Session, col, func, select

from app.api.attendee.models import Attendees
from app.api.popup.models import Popups
from app.api.waiver import crud
from app.api.waiver.coverage import ResignBoundary, resign_boundary
from app.api.waiver.evidence import (
    legacy_approval_hmac,
    legacy_archive_hmac,
    verify_legacy_approval,
    verify_legacy_archive,
)
from app.api.waiver.http import waiver_conflict
from app.api.waiver.models import WaiverLegacyRecord
from app.api.waiver.schemas import NameText, Sha256, WaiverInput, WaiverVoid
from app.api.waiver.smartwaiver import (
    PDF_LIMIT,
    PENDING,
    ImportRow,
    LegacyParticipant,
    LegacyPDFIssue,
    LegacyRowResult,
    ParsedCSV,
    normalized_name,
    read_csv,
    read_pdfs,
    signing_bounds,
    validate_signing,
)
from app.core.config import settings
from app.services.storage import get_waiver_storage
from app.utils.email import normalize_email

LegacyState = Literal["unmatched", "proposed", "legacy", "rejected"]
MatchAction = Literal["confirm", "reject", "match"]
_LEGACY_STATES = get_args(LegacyState)


class LegacyImportReport(BaseModel):
    photo_consent_warning: str | None
    dry_run: bool
    total: int
    pending_verification: int = 0
    pdfs_missing: int = 0
    pdfs_not_in_csv: int = 0
    imported: int
    duplicates: int
    invalid: int
    pdfs_linked: int
    rows: list[LegacyRowResult]
    pdf_issues: list[LegacyPDFIssue]


class LegacyProposal(BaseModel):
    attendee_id: UUID
    score: int
    matched_on: list[Literal["name", "email", "date_of_birth"]]


class LegacyCandidate(LegacyProposal):
    attendee_name: str


class LegacyWaiverPublic(BaseModel):
    id: UUID
    approval_revision: UUID
    source_waiver_id: str
    participant: LegacyParticipant | None
    status: LegacyState
    proposals: list[LegacyCandidate]
    matched_attendee_id: UUID | None
    matched_attendee_name: str | None
    matched_at: datetime | None
    coverage_verified_at: datetime | None
    coverage_unverifiable: bool
    original_pdf_sha256: str | None
    current_cutoff_version_id: UUID | None


class LegacyRecords(BaseModel):
    results: list[LegacyWaiverPublic]
    total: int


class LegacyMatch(BaseModel):
    attendee_id: UUID


class LegacyAttendeeSearch(WaiverInput):
    search: NameText
    limit: int = Field(default=20, ge=1, le=200)


class LegacyAttendeeResult(BaseModel):
    attendee_id: UUID
    name: str


class LegacyApproval(WaiverInput):
    expected_attendee_id: UUID
    expected_approval_revision: UUID
    expected_archive_sha256: Sha256
    expected_cutoff_version_id: UUID | None


class _LegacyReviewTarget(WaiverInput):
    expected_attendee_id: UUID | None
    expected_approval_revision: UUID


class LegacyManualMatch(_LegacyReviewTarget):
    attendee_id: UUID


class LegacyReject(_LegacyReviewTarget):
    reason: str | None = None

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, reason: str | None) -> str | None:
        return WaiverVoid(reason=reason).reason if reason is not None else None


@dataclass(frozen=True, slots=True)
class _ReviewInput:
    participant: LegacyParticipant
    proposals: list[LegacyProposal]


def _parse_participant(record: WaiverLegacyRecord) -> LegacyParticipant | None:
    data = record.source_data
    if not isinstance(data, dict):
        return None
    # Stored inputs must have the same shape as a serialized Smartwaiver row,
    # not a coercible timestamp, a missing field, or an earlier import format.
    for key, value in data.items():
        if value is None or (key == "photo_consent" and isinstance(value, bool)):
            continue
        max_length = 3 * 512 + 2 if key == "guardian_name" else 512
        if not isinstance(value, str) or not 0 < len(value) <= max_length:
            return None
    try:
        participant = LegacyParticipant.model_validate(data)
        validate_signing(
            participant.date_of_birth,
            participant.signed_at,
            participant.unzoned_waiver_date,
        )
        if (
            not participant.first_name.strip()
            or not participant.last_name.strip()
            or participant.model_dump(mode="json") != data
            or participant.participant_key != record.participant_key
        ):
            return None
    except ValueError:
        return None
    return participant


def _review_input(record: WaiverLegacyRecord) -> _ReviewInput | None:
    raw_proposals = record.proposals
    if (
        record.status not in _LEGACY_STATES
        or not isinstance(raw_proposals, list)
        or len(raw_proposals) > 5
    ):
        return None
    participant = _parse_participant(record)
    if participant is None:
        return None
    proposals = []
    try:
        for item in raw_proposals:
            if not isinstance(item, dict) or len(item) != 3:
                return None
            attendee_id = item.get("attendee_id")
            score = item.get("score")
            if (
                not isinstance(attendee_id, str)
                or len(attendee_id) != 36
                or not isinstance(score, int)
                or (item.get("matched_on"), score)
                not in (
                    (["name", "email"], 6),
                    (["name", "date_of_birth"], 7),
                    (["name", "email", "date_of_birth"], 9),
                )
            ):
                return None
            proposal = LegacyProposal.model_validate(item)
            if proposal.model_dump(mode="json") != item or any(
                p.attendee_id == proposal.attendee_id for p in proposals
            ):
                return None
            proposals.append(proposal)
    except ValidationError:
        return None
    return _ReviewInput(participant, proposals)


def _records(popup: Popups):
    return select(WaiverLegacyRecord).where(
        WaiverLegacyRecord.tenant_id == popup.tenant_id,
        WaiverLegacyRecord.popup_id == popup.id,
    )


def _attendees(popup: Popups):
    return select(
        Attendees.id, Attendees.name, Attendees.email, Attendees.waiver_authority_dob
    ).where(Attendees.tenant_id == popup.tenant_id, Attendees.popup_id == popup.id)


def _proposals(
    participant: LegacyParticipant,
    attendees_by_name: dict[str, list[tuple[UUID, str | None, date | None]]],
) -> list[LegacyProposal]:
    full_name = " ".join(
        filter(
            None,
            (participant.first_name, participant.middle_name, participant.last_name),
        )
    )
    names = {
        normalized_name(full_name),
        normalized_name(f"{participant.first_name} {participant.last_name}"),
    }
    email = normalize_email(participant.email)
    proposals = []
    for name in names:
        for attendee_id, candidate_email, dob in attendees_by_name.get(name, ()):
            if dob is not None and dob != participant.date_of_birth:
                continue
            matched_on: list[Literal["name", "email", "date_of_birth"]] = ["name"]
            score = 4
            if email and email == candidate_email:
                matched_on.append("email")
                score += 2
            if dob is not None:
                matched_on.append("date_of_birth")
                score += 3
            if score > 4:
                proposals.append(
                    LegacyProposal(
                        attendee_id=attendee_id, score=score, matched_on=matched_on
                    )
                )
    return sorted(
        proposals, key=lambda proposal: (-proposal.score, proposal.attendee_id)
    )[:5]


def _pdf_key(tenant_id: UUID, popup_id: UUID, digest: str) -> str:
    return f"{tenant_id}/waivers/{popup_id}/legacy/{digest}.pdf"


def _clear_approval(record: WaiverLegacyRecord) -> None:
    record.coverage_verified_at = None
    record.coverage_hmac = None
    record.coverage_hmac_key_id = None
    record.coverage_approver_user_id = None
    record.coverage_resign_cutoff = None


def _seal_archive(record: WaiverLegacyRecord, object_key: str, digest: str) -> None:
    key_id = settings.WAIVER_HMAC_ACTIVE_KEY_ID
    try:
        if not key_id:
            raise ValueError("Missing active key ID")
        record.archive_hmac = legacy_archive_hmac(record, key_id, object_key, digest)
    except ValueError as exc:
        raise HTTPException(503, "The waiver archive seal key is unavailable.") from exc
    record.archive_hmac_key_id = key_id
    record.original_pdf_object_key = object_key
    record.original_pdf_sha256 = digest
    _clear_approval(record)


def _archive_is_sealed(record: WaiverLegacyRecord) -> bool:
    digest = record.original_pdf_sha256
    return bool(
        digest
        and record.original_pdf_object_key
        == _pdf_key(record.tenant_id, record.popup_id, digest)
        and verify_legacy_archive(record)
    )


def _has_archive_link(record: WaiverLegacyRecord) -> bool:
    return any(
        value is not None
        for value in (
            record.original_pdf_object_key,
            record.original_pdf_sha256,
            record.archive_hmac,
            record.archive_hmac_key_id,
            record.coverage_hmac,
        )
    )


def import_smartwaiver(
    db: Session,
    popup: Popups,
    actor: crud.WaiverActor,
    csv_file: BinaryIO,
    pdf_files: Sequence[tuple[str, BinaryIO]] = (),
    pdf_zip: BinaryIO | None = None,
    *,
    dry_run: bool = False,
) -> LegacyImportReport:
    parsed = read_csv(csv_file)
    # Finish validation before acquiring a connection or the popup import lock.
    # Replay validated originals from disk, not a batch-sized list of bytes.
    with TemporaryFile() as spool:
        entries: list[LegacyPDFIssue | tuple[int, str, int]] = []
        for item in read_pdfs(pdf_files, pdf_zip, parsed.known_ids):
            if isinstance(item, LegacyPDFIssue):
                entries.append(item)
            else:
                index, source_id, pdf = item
                entries.append((index, source_id, spool.write(pdf)))
        spool.seek(0)
        return _apply_import(
            db,
            popup,
            actor,
            parsed,
            entries,
            spool,
            csv_only=not pdf_files and pdf_zip is None,
            dry_run=dry_run,
        )


def _apply_import(
    db: Session,
    popup: Popups,
    actor: crud.WaiverActor,
    parsed: ParsedCSV,
    entries: list[LegacyPDFIssue | tuple[int, str, int]],
    spool: BinaryIO,
    *,
    csv_only: bool,
    dry_run: bool,
) -> LegacyImportReport:
    rows = parsed.rows
    source_ids = {row.source_id for row in rows if isinstance(row, ImportRow)}
    # Serialize imports only within this popup: family members share a PDF, and a
    # later batch must see any previously archived hash before accepting bytes.
    query = (
        _records(popup)
        .where(col(WaiverLegacyRecord.source_waiver_id).in_(source_ids))
        .order_by(WaiverLegacyRecord.id)
    )
    if not dry_run:
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
            {"scope": f"smartwaiver-import:{popup.tenant_id}:{popup.id}"},
        )
        query = query.with_for_update()
    existing = db.exec(query).all() if source_ids else []
    by_source = defaultdict(list)
    by_participant = {}
    for record in existing:
        if dry_run:
            # Simulate attachments and seals only on detached objects.
            db.expunge(record)
        by_source[record.source_waiver_id].append(record)
        by_participant[record.source_waiver_id, record.participant_key] = record

    attendees_by_name = defaultdict(list)
    if any(
        isinstance(row, ImportRow)
        and (row.source_id, row.participant.participant_key) not in by_participant
        for row in rows
    ):
        for attendee_id, name, email, dob in db.exec(_attendees(popup)):
            attendees_by_name[normalized_name(name)].append(
                (attendee_id, normalize_email(email), dob)
            )

    report = LegacyImportReport(
        photo_consent_warning=parsed.photo_consent_warning,
        dry_run=dry_run,
        total=len(rows),
        imported=0,
        duplicates=0,
        invalid=0,
        pdfs_linked=0,
        rows=[],
        pdf_issues=[],
    )
    new_record_ids = set()
    # A fresh seal requires the participant's provenance in the submitted CSV.
    eligible_ids = set()
    for row in rows:
        if isinstance(row, LegacyRowResult):
            report.rows.append(row)
            report.invalid += 1
            continue
        if (row.participant.source_status or "").casefold() == PENDING.casefold():
            report.pending_verification += 1
        participant_key = row.participant.participant_key
        key = row.source_id, participant_key
        if key in by_participant:
            duplicate = by_participant[key]
            review = _review_input(duplicate)
            issue = (
                "invalid_field"
                if review is None
                else "conflicting_signed_at"
                if review.participant.signed_at != row.participant.signed_at
                else None
            )
            if issue is not None:
                report.rows.append(
                    LegacyRowResult(row=row.row, outcome="invalid", issue=issue)
                )
                report.invalid += 1
                continue
            if duplicate.source_data == row.participant.model_dump(mode="json"):
                eligible_ids.add(duplicate.id)
            report.rows.append(LegacyRowResult(row=row.row, outcome="duplicate"))
            report.duplicates += 1
            continue
        proposals = _proposals(row.participant, attendees_by_name)
        record = WaiverLegacyRecord(
            tenant_id=popup.tenant_id,
            popup_id=popup.id,
            source_waiver_id=row.source_id,
            participant_key=participant_key,
            source_data=row.participant.model_dump(mode="json"),
            proposals=[item.model_dump(mode="json") for item in proposals],
            status="proposed" if proposals else "unmatched",
        )
        if not dry_run:
            db.add(record)
        new_record_ids.add(record.id)
        eligible_ids.add(record.id)
        by_source[row.source_id].append(record)
        by_participant[key] = record
        report.rows.append(LegacyRowResult(row=row.row, outcome="imported"))
        report.imported += 1

    storage = None
    uploaded_keys = set()
    for index_or_issue in entries:
        if isinstance(index_or_issue, LegacyPDFIssue):
            if index_or_issue.issue == "no_participant_row":
                report.pdfs_not_in_csv += 1
            else:
                report.pdf_issues.append(index_or_issue)
            continue
        index, source_id, size = index_or_issue
        pdf = spool.read(size)
        records = by_source[source_id]
        digest = sha256(pdf).hexdigest()
        sealed = [record for record in records if _has_archive_link(record)]
        if any(
            record.original_pdf_sha256 != digest
            or _parse_participant(record) is None
            or not _archive_is_sealed(record)
            for record in sealed
        ):
            report.pdf_issues.append(LegacyPDFIssue(file=index, issue="pdf_conflict"))
            continue
        key = _pdf_key(popup.tenant_id, popup.id, digest)
        links = [
            record
            for record in records
            if record.id in eligible_ids and not _has_archive_link(record)
        ]
        if not links and not sealed:
            report.pdf_issues.append(LegacyPDFIssue(file=index, issue="pdf_conflict"))
            continue
        for record in links:
            _seal_archive(record, key, digest)
        # Reimporting the same original never rewrites a sealed archive.
        if not dry_run and links and key not in uploaded_keys and not sealed:
            try:
                if storage is None:
                    storage = get_waiver_storage()
                if storage is None:
                    raise RuntimeError("Private waiver bucket unavailable")
                storage.upload_bytes(key, pdf, "application/pdf")
            except Exception as exc:
                logger.warning(
                    "Smartwaiver archive unavailable ({})", type(exc).__name__
                )
                raise HTTPException(
                    503, "The private waiver archive is unavailable."
                ) from exc
            uploaded_keys.add(key)
        for record in links:
            report.pdfs_linked += 1
            if not dry_run and record.id not in new_record_ids:
                crud.audit(
                    db, popup, actor, "legacy_record", record.id, "legacy_pdf_attached"
                )

    for records in by_source.values():
        # Add participants from a later CSV to the already archived original.
        if csv_only:
            originals = {
                (record.original_pdf_object_key, record.original_pdf_sha256)
                for record in records
                if record.original_pdf_object_key
                and record.original_pdf_sha256
                and _parse_participant(record) is not None
                and _archive_is_sealed(record)
            }
            if len(originals) == 1:
                pdf_key, pdf_digest = originals.pop()
                for record in records:
                    if record.id in new_record_ids:
                        _seal_archive(record, pdf_key, pdf_digest)
                        report.pdfs_linked += 1
        for record in records:
            if record.id in eligible_ids and not _archive_is_sealed(record):
                report.pdfs_missing += 1
            if not dry_run and record.id in new_record_ids:
                crud.audit(
                    db, popup, actor, "legacy_record", record.id, "legacy_imported"
                )
    if not dry_run:
        db.commit()
    return report


def _approval_unverifiable(
    record: WaiverLegacyRecord, boundary: ResignBoundary, verified: bool
) -> bool:
    return record.coverage_hmac is not None and (boundary.unverifiable or not verified)


def _record_result(
    record: WaiverLegacyRecord,
    review: _ReviewInput | None,
    names: dict[UUID, str],
    boundary: ResignBoundary,
) -> LegacyWaiverPublic:
    verified = verify_legacy_approval(record)
    return LegacyWaiverPublic(
        id=record.id,
        approval_revision=record.approval_revision,
        source_waiver_id=record.source_waiver_id,
        participant=review.participant if review is not None else None,
        status=record.status if record.status in _LEGACY_STATES else "unmatched",
        proposals=[
            LegacyCandidate(**item.model_dump(), attendee_name=names[item.attendee_id])
            for item in (review.proposals if review is not None else ())
            if item.attendee_id in names
        ],
        matched_attendee_id=record.matched_attendee_id,
        matched_attendee_name=names.get(record.matched_attendee_id)
        if record.matched_attendee_id is not None
        else None,
        matched_at=record.matched_at,
        coverage_verified_at=(
            record.coverage_verified_at
            if not boundary.unverifiable
            and record.coverage_resign_cutoff == boundary.published_at
            and verified
            else None
        ),
        coverage_unverifiable=_approval_unverifiable(record, boundary, verified),
        original_pdf_sha256=record.original_pdf_sha256
        if review is not None and _archive_is_sealed(record)
        else None,
        current_cutoff_version_id=boundary.version_id,
    )


def _review_attendee_ids(
    record: WaiverLegacyRecord, review: _ReviewInput | None
) -> Iterator[UUID]:
    if record.matched_attendee_id is not None:
        yield record.matched_attendee_id
    if review is not None:
        for proposal in review.proposals:
            yield proposal.attendee_id


def _attendee_names(db: Session, popup: Popups, ids: set[UUID]) -> dict[UUID, str]:
    if not ids:
        return {}
    return dict(
        db.exec(
            select(Attendees.id, Attendees.name).where(
                Attendees.tenant_id == popup.tenant_id,
                Attendees.popup_id == popup.id,
                col(Attendees.id).in_(ids),
            )
        ).all()
    )


def list_records(
    db: Session,
    popup: Popups,
    actor: crud.WaiverActor,
    *,
    status: LegacyState | None,
    source_waiver_id: str | None,
    attendee_id: UUID | None,
    has_pdf: bool | None,
    limit: int,
    offset: int,
    pending_only: bool = False,
) -> LegacyRecords:
    query = _records(popup)
    if pending_only:
        query = query.where(
            func.lower(col(WaiverLegacyRecord.source_data)["source_status"].as_string())
            == PENDING.lower()
        )
    if status is not None:
        query = query.where(WaiverLegacyRecord.status == status)
    if source_waiver_id is not None:
        query = query.where(WaiverLegacyRecord.source_waiver_id == source_waiver_id)
    if attendee_id is not None:
        query = query.where(WaiverLegacyRecord.matched_attendee_id == attendee_id)
    if has_pdf is not None:
        linked = and_(
            col(WaiverLegacyRecord.original_pdf_sha256).is_not(None),
            col(WaiverLegacyRecord.original_pdf_object_key).is_not(None),
            col(WaiverLegacyRecord.archive_hmac).is_not(None),
            col(WaiverLegacyRecord.archive_hmac_key_id).is_not(None),
        )
        query = query.where(linked if has_pdf else ~linked)
    total = db.exec(select(func.count()).select_from(query.subquery())).one()
    records = db.exec(
        query.order_by(WaiverLegacyRecord.source_waiver_id, WaiverLegacyRecord.id)
        .offset(offset)
        .limit(limit)
    ).all()
    reviewed = [(record, _review_input(record)) for record in records]
    ids = {
        attendee_id
        for record, review in reviewed
        for attendee_id in _review_attendee_ids(record, review)
    }
    names = _attendee_names(db, popup, ids)
    boundary = resign_boundary(db, popup.tenant_id, popup.id)
    result = LegacyRecords(
        total=total,
        results=[
            _record_result(record, review, names, boundary)
            for record, review in reviewed
        ],
    )
    crud.audit(
        db,
        popup,
        actor,
        "popup",
        popup.id,
        "legacy_list",
        result_count=str(len(records)),
        outcome="success",
    )
    db.commit()
    return result


def search_attendees(
    db: Session, popup: Popups, body: LegacyAttendeeSearch
) -> list[LegacyAttendeeResult]:
    rows = db.exec(
        select(Attendees.id, Attendees.name)
        .where(
            Attendees.tenant_id == popup.tenant_id,
            Attendees.popup_id == popup.id,
            col(Attendees.name).icontains(body.search, autoescape=True),
        )
        .order_by(Attendees.name, Attendees.id)
        .limit(body.limit)
    )
    return [LegacyAttendeeResult(attendee_id=id_, name=name) for id_, name in rows]


def _lock_attendee(db: Session, popup: Popups, attendee_id: UUID | None) -> UUID | None:
    return db.exec(
        select(Attendees.id)
        .where(
            Attendees.tenant_id == popup.tenant_id,
            Attendees.popup_id == popup.id,
            Attendees.id == attendee_id,
        )
        .with_for_update(read=True, key_share=True)
    ).one_or_none()


def _find_record(
    db: Session, popup: Popups, record_id: UUID, *, lock: bool = False
) -> WaiverLegacyRecord:
    query = _records(popup).where(WaiverLegacyRecord.id == record_id)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    record = db.exec(query).one_or_none()
    if record is None:
        raise HTTPException(404, "Legacy record not found.")
    return record


def review_match(
    db: Session,
    popup: Popups,
    actor: crud.WaiverActor,
    record_id: UUID,
    action: MatchAction,
    attendee_id: UUID | None = None,
    *,
    expected: _LegacyReviewTarget | None = None,
    rejection_reason: str | None = None,
) -> LegacyWaiverPublic:
    record = _find_record(db, popup, record_id, lock=True)
    if action != "confirm" and (
        expected is None
        or expected.expected_attendee_id != record.matched_attendee_id
        or expected.expected_approval_revision != record.approval_revision
    ):
        raise waiver_conflict(
            "review_changed", "Reload the waiver and review it again."
        )
    crud.get_template(db, popup, shared=True)
    boundary = resign_boundary(db, popup.tenant_id, popup.id)
    unverifiable = _approval_unverifiable(
        record, boundary, verify_legacy_approval(record)
    )
    if unverifiable and (action != "reject" or rejection_reason is None):
        raise waiver_conflict(
            "evidence_unverifiable",
            "Reject this waiver with a reason or restore its verification key.",
        )
    previous = record.matched_attendee_id
    if action == "reject":
        record.status = "rejected"
        record.matched_attendee_id = None
        record.matched_at = None
        review = _review_input(record)
    else:
        review = _review_input(record)
        if review is None:
            raise waiver_conflict(
                "evidence_unverifiable",
                "Reject this record. Its imported details are invalid.",
            )
        if _lock_attendee(db, popup, attendee_id) is None:
            raise HTTPException(404, "Attendee not found.")
        if action == "confirm" and (
            record.status != "proposed"
            or not any(item.attendee_id == attendee_id for item in review.proposals)
        ):
            raise waiver_conflict(
                "review_changed", "Select a proposed attendee or match manually."
            )
        record.status = "legacy"
        record.matched_attendee_id = attendee_id
        record.matched_at = datetime.now(UTC)
    if action == "reject" or previous != record.matched_attendee_id:
        _clear_approval(record)
    crud.audit(
        db,
        popup,
        actor,
        "legacy_record",
        record_id,
        "legacy_coverage_void" if unverifiable else f"legacy_{action}",
        **{
            key: str(value)
            for key, value in (
                ("previous_attendee_id", previous),
                ("attendee_id", attendee_id),
                ("reason", rejection_reason),
            )
            if value is not None
        },
    )
    db.flush()
    db.refresh(record, ["approval_revision"])
    names = _attendee_names(db, popup, set(_review_attendee_ids(record, review)))
    result = _record_result(record, review, names, boundary)
    db.commit()
    return result


def _read_original(
    record: WaiverLegacyRecord, participant: LegacyParticipant | None
) -> bytes:
    object_key = record.original_pdf_object_key
    digest = record.original_pdf_sha256
    if object_key is None and digest is None:
        raise HTTPException(404, "Original PDF not found.")
    try:
        if (
            participant is None
            or object_key is None
            or digest is None
            or not _archive_is_sealed(record)
        ):
            raise ValueError("Invalid archive seal")
        storage = get_waiver_storage()
        if storage is None:
            raise RuntimeError("Private waiver bucket unavailable")
        pdf = storage.download_bytes(object_key, max_bytes=PDF_LIMIT)
        if not hmac.compare_digest(sha256(pdf).hexdigest(), digest):
            raise ValueError("Archived PDF digest mismatch")
    except Exception as exc:
        logger.warning(
            "Legacy waiver PDF unavailable: {} ({})", record.id, type(exc).__name__
        )
        raise HTTPException(503, "The original PDF is unavailable.") from exc
    return pdf


def download_original(
    db: Session, popup: Popups, actor: crud.WaiverActor, record_id: UUID
) -> bytes:
    record = _find_record(db, popup, record_id)
    pdf = _read_original(record, _parse_participant(record))
    crud.audit(db, popup, actor, "legacy_record", record_id, "legacy_pdf_download")
    db.commit()
    return pdf


def verify_legacy_coverage(
    db: Session,
    popup: Popups,
    record_id: UUID,
    actor: crud.WaiverActor,
    body: LegacyApproval,
) -> LegacyWaiverPublic:
    """Record an admin attestation that the archived original covers the match."""
    record = _find_record(db, popup, record_id, lock=True)
    # Hold the same template lock that publish takes exclusively when a template exists.
    crud.get_template(db, popup, shared=True)
    boundary = resign_boundary(db, popup.tenant_id, popup.id)
    if boundary.unverifiable:
        raise waiver_conflict(
            "evidence_unverifiable", "The re-sign requirement can't be verified."
        )
    if (
        record.status != "legacy"
        or record.matched_at is None
        or record.matched_attendee_id != body.expected_attendee_id
        or record.approval_revision != body.expected_approval_revision
        or record.original_pdf_sha256 != body.expected_archive_sha256
        or boundary.version_id != body.expected_cutoff_version_id
        or _lock_attendee(db, popup, body.expected_attendee_id) is None
    ):
        raise waiver_conflict(
            "review_changed", "Reload the waiver and review it again."
        )
    verified = verify_legacy_approval(record)
    if _approval_unverifiable(record, boundary, verified):
        raise waiver_conflict(
            "evidence_unverifiable",
            "Reject this waiver with a reason or restore its verification key.",
        )
    review = _review_input(record)
    if review is None:
        raise waiver_conflict(
            "evidence_unverifiable",
            "Reject this record. Its imported details are invalid.",
        )
    if (
        not record.original_pdf_object_key
        or not record.archive_hmac
        or not record.archive_hmac_key_id
    ):
        raise waiver_conflict(
            "review_changed", "Import the original PDF before approving coverage."
        )
    _read_original(record, review.participant)
    cutoff = boundary.published_at
    earliest, _ = signing_bounds(
        review.participant.signed_at, review.participant.unzoned_waiver_date
    )
    dob = review.participant.date_of_birth
    if not review.participant.guardian_name and crud.age_on(dob, earliest.date()) < 18:
        raise waiver_conflict(
            "guardian_required",
            "The attendee may have been under 18 at signing. No guardian is recorded.",
        )
    if cutoff is not None and earliest < cutoff:
        raise waiver_conflict(
            "review_changed",
            "The earliest possible signing time predates the required re-sign.",
        )
    if record.coverage_resign_cutoff != cutoff or not verified:
        key_id = settings.WAIVER_HMAC_ACTIVE_KEY_ID
        if actor.user_id is None or not key_id:
            raise HTTPException(503, "Waiver approval is unavailable.")
        record.coverage_verified_at = datetime.now(UTC)
        record.coverage_approver_user_id = actor.user_id
        record.coverage_resign_cutoff = cutoff
        record.coverage_hmac_key_id = key_id
        try:
            record.coverage_hmac = legacy_approval_hmac(record, key_id)
        except ValueError as exc:
            raise HTTPException(503, "Waiver approval is unavailable.") from exc
        crud.audit(
            db,
            popup,
            actor,
            "legacy_record",
            record_id,
            "legacy_coverage_verified",
            attendee_id=str(record.matched_attendee_id),
            pdf_sha256=str(record.original_pdf_sha256),
        )
        db.flush()
        db.refresh(record, ["approval_revision"])
    names = _attendee_names(db, popup, set(_review_attendee_ids(record, review)))
    result = _record_result(record, review, names, boundary)
    db.commit()
    return result
