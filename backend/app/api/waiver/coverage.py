"""Resolve clearance from authenticated rows, never from archived objects."""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from itertools import groupby
from threading import Lock
from uuid import UUID

from cachetools import LRUCache
from loguru import logger
from sqlalchemy import LargeBinary, and_, any_, bindparam, func, literal, tuple_
from sqlalchemy.dialects.postgresql import ARRAY, aggregate_order_by
from sqlalchemy.orm import defer
from sqlmodel import Session, col, select

from app.api.waiver.evidence import (
    verify_execution_metadata,
    verify_legacy_approval,
    verify_membership,
    verify_publication,
    verify_void,
)
from app.api.waiver.models import (
    WaiverLegacyRecord,
    WaiverSignature,
    WaiverSignatureParticipant,
    WaiverTemplateVersion,
)
from app.api.waiver.schemas import WaiverStatus
from app.core.config import settings

_BATCH = 128
_flag_lock = Lock()


def _includes(column, ids: Collection[UUID]):
    return column == any_(bindparam(None, list(ids), type_=ARRAY(column.type)))


def flag_evidence(event: str, entity_id: UUID) -> None:
    with _flag_lock:
        _flag_once(event, entity_id)


@lru_cache(maxsize=8192)
def _flag_once(event: str, entity_id: UUID) -> None:
    # Security audit log: one warning per evidence/event in this worker's bounded cache.
    logger.bind(waiver_event=event, waiver_entity_id=str(entity_id)).warning(
        "Waiver evidence audit: {} ({})", event, entity_id
    )


def published_versions(tenant_id: UUID, popup_id: UUID):
    return (
        select(WaiverTemplateVersion)
        .where(
            WaiverTemplateVersion.tenant_id == tenant_id,
            WaiverTemplateVersion.popup_id == popup_id,
        )
        .order_by(col(WaiverTemplateVersion.version_number).desc())
    )


def publication_is_verified(version: WaiverTemplateVersion) -> bool:
    if verify_publication(version):
        return True
    flag_evidence("publication_unverifiable", version.id)
    return False


@dataclass(frozen=True, slots=True)
class ResignBoundary:
    version_id: UUID | None = None
    version_number: int | None = None
    published_at: datetime | None = None
    unverifiable: bool = False


@dataclass(slots=True)
class PublicationPolicy:
    latest: WaiverTemplateVersion | None
    current: WaiverTemplateVersion | None
    versions: dict[UUID, tuple[int, str]]
    boundary: ResignBoundary


def publication_policy(
    db: Session, tenant_id: UUID, popup_id: UUID
) -> PublicationPolicy:
    latest = current = None
    versions = {}
    boundary = None
    for version in db.exec(
        published_versions(tenant_id, popup_id).execution_options(
            populate_existing=True
        )
    ):
        if latest is None:
            latest = version
        if not publication_is_verified(version):
            # An unauthenticated row cannot say whether it set a cutoff.
            # An already verified newer cutoff supersedes any older one.
            if boundary is None:
                boundary = ResignBoundary(unverifiable=True)
            continue
        versions[version.id] = (version.version_number, version.content_sha256)
        if current is None:
            current = version
        if version.requires_resign and boundary is None:
            boundary = ResignBoundary(
                version.id, version.version_number, version.published_at
            )
    return PublicationPolicy(latest, current, versions, boundary or ResignBoundary())


def resign_boundary(db: Session, tenant_id: UUID, popup_id: UUID) -> ResignBoundary:
    return publication_policy(db, tenant_id, popup_id).boundary


def effective_void(signature: WaiverSignature) -> bool:
    if signature.void_hmac is not None:
        if verify_void(signature):
            return True
        flag_evidence("void_unverifiable", signature.id)
    elif signature.voided_at is not None or signature.void_reason is not None:
        flag_evidence("unsealed_void_ignored", signature.id)
    return False


@dataclass(slots=True)
class Coverage:
    signed: set[UUID] = field(default_factory=set)
    legacy: set[UUID] = field(default_factory=set)
    unverifiable: set[UUID] = field(default_factory=set)
    outdated: set[UUID] = field(default_factory=set)
    cutoff_unverifiable: bool = False

    def status(self, attendee_id: UUID) -> WaiverStatus:
        if self.cutoff_unverifiable or attendee_id in self.unverifiable:
            return WaiverStatus.UNVERIFIABLE
        if attendee_id in self.signed:
            return WaiverStatus.SIGNED
        if attendee_id in self.legacy:
            return WaiverStatus.LEGACY
        if attendee_id in self.outdated:
            return WaiverStatus.OUTDATED
        return WaiverStatus.MISSING

    def filter(self, column, status: WaiverStatus):
        if self.cutoff_unverifiable:
            return literal(status == WaiverStatus.UNVERIFIABLE)
        if status == WaiverStatus.UNVERIFIABLE:
            ids = self.unverifiable
        elif status == WaiverStatus.SIGNED:
            ids = self.signed - self.unverifiable
        elif status == WaiverStatus.LEGACY:
            ids = self.legacy - self.unverifiable - self.signed
        elif status == WaiverStatus.OUTDATED:
            ids = self.outdated - self.unverifiable - self.signed - self.legacy
        else:
            ids = self.unverifiable | self.signed | self.legacy | self.outdated
        # A set-returning function decodes this *bound* UUID array once. A
        # text-to-array cast inside ANY can be repeated for each attendee.
        packed = "{" + ",".join(map(str, ids)) + "}"
        included = column.in_(
            select(func.unnest(literal(packed).cast(ARRAY(column.type))))
        )
        return ~included if status == WaiverStatus.MISSING else included

    def add_native(self, other: "Coverage") -> None:
        self.signed.update(other.signed)
        self.outdated.update(other.outdated)
        self.unverifiable.update(other.unverifiable)


def _classify_rows(coverage, rows, versions, boundary):
    for signature, records in groupby(rows, key=lambda row: row[0]):
        if effective_void(signature):
            continue
        members = {id_ for id_ in signature.sealed_attendee_ids if id_ is not None}
        if not verify_membership(signature):
            # The stored array and participant rows are both candidate
            # identities, but neither is allowed to hide the other.
            coverage.unverifiable.update(members)
            coverage.unverifiable.update(
                p.attendee_id for _, p in records if p is not None
            )
            flag_evidence("execution_unverifiable", signature.id)
            continue
        signers = []
        for _, participant in records:
            if participant is None:
                continue
            if participant.attendee_id in members:
                signers.append(participant)
            else:
                flag_evidence("unsealed_participant_ignored", signature.id)
        version = versions.get(signature.version_id)
        if (
            signature.void_hmac is not None
            or version is None
            or version[1] != signature.content_sha256
            or not verify_execution_metadata(signature, signers)
        ):
            coverage.unverifiable.update(members)
            flag_evidence("execution_unverifiable", signature.id)
        elif (
            boundary.version_number is not None and version[0] < boundary.version_number
        ):
            coverage.outdated.update(members)
        else:
            coverage.signed.update(members)


# The worker retains only authenticated results (IDs, not signer PII/marks).
# Bound by attendee-set entries rather than by number of gatherings.
def _weight(entry):
    _, c = entry
    return 1 + sum(map(len, (c.signed, c.outdated, c.unverifiable)))


_native_cache = LRUCache(maxsize=64 * 1024, getsizeof=_weight)
_cache_lock = Lock()
_SHARDS = 16


def _popup_native(db, tenant_id, popup_id, boundary, versions):
    sig = WaiverSignature
    part = WaiverSignatureParticipant
    # Losing or replacing even a historical key must immediately invalidate
    # old results. Don't retain retired keys in the cache.
    keys = frozenset(
        (name, sha256(key.get_secret_value().encode()).digest())
        for name, key in settings.WAIVER_HMAC_KEYS.items()
    )
    scope = (tenant_id, popup_id, boundary, frozenset(versions.items()), keys)
    with _cache_lock:
        known = {
            i: entry
            for i in range(_SHARDS)
            if (entry := _native_cache.get((scope, i))) is not None
        }

    # Fixed shards avoid rechecking thousands of unchanged executions after a
    # single write. Include all participants (even extra or missing ones).
    def bucket(column):
        return (func.get_byte(func.uuid_send(column), 0) % _SHARDS).label("shard")

    # Union the two scoped indexes rather than probing the participants once
    # per signature. record_send frames and types the inputs; missing, extra
    # and reassigned participants change the digest. Even an explicit write
    # of an old proof_revision gets a new database nonce.
    scoped = and_(sig.tenant_id == tenant_id, sig.popup_id == popup_id)
    membership = col(part.signature_id) == col(sig.id)
    shard = bucket(sig.id)
    proofs = (
        select(
            shard,
            func.record_send(
                tuple_(sig.id, sig.proof_revision, sig.record_hmac, sig.void_hmac)
            ).label("token"),
        )
        .where(scoped)
        .union_all(
            select(
                bucket(part.signature_id),
                func.record_send(
                    tuple_(part.signature_id, part.id, part.proof_revision)
                ),
            ).where(part.tenant_id == tenant_id, part.popup_id == popup_id)
        )
        .subquery()
    )
    stamps_query = select(
        proofs.c.shard,
        func.sha256(
            func.string_agg(
                proofs.c.token, aggregate_order_by(literal(b""), proofs.c.token)
            ),
            type_=LargeBinary,
        ).label("digest"),
    ).group_by(proofs.c.shard)
    if known:
        live = db.exec(stamps_query).all()
        if all(i in known and known[i][0] == digest for i, digest in live):
            result = Coverage()
            for i, _ in live:
                result.add_native(known[i][1])
            return result
    stamps = stamps_query.cte("current_proofs")
    # The digest and the rows checked on a miss come from ONE statement's
    # MVCC snapshot. No read/check/read race; arbitrary DML, including a
    # rollback or a replay of a stored HMAC, can't poison a cached result.
    miss = ~tuple_(stamps.c.shard, stamps.c.digest).in_(
        [(i, d) for i, (d, _) in known.items()]
    )
    rows = db.exec(
        select(stamps.c.shard, stamps.c.digest, sig, part)
        .select_from(stamps)
        .outerjoin(sig, and_(miss, scoped, shard == stamps.c.shard))
        .outerjoin(part, membership)
        .options(
            defer(col(sig.signature_data), raiseload=True),
            defer(col(part.child_signature_data), raiseload=True),
        )
        .order_by(stamps.c.shard, sig.id)
        .execution_options(populate_existing=True, yield_per=_BATCH)
    )
    result = Coverage()
    for (i, stamp), shard_rows in groupby(rows, key=lambda row: (row[0], row[1])):
        if i in known and known[i][0] == stamp:
            current = known[i][1]
        else:
            current = Coverage()
            _classify_rows(
                current, ((row[2], row[3]) for row in shard_rows), versions, boundary
            )
            entry = (stamp, current)
            if _weight(entry) <= _native_cache.maxsize:
                with _cache_lock:
                    _native_cache[scope, i] = entry
        result.add_native(current)
    return result


def _selected_native(db, tenant_id, popup_id, ids, boundary, versions):
    coverage = Coverage()
    # A single UUID array keeps the candidate filter out of each evidence query.
    # In particular, don't combine an open-ended attendee subquery and array
    # overlap under OR: Postgres can rescan that subquery for every execution.
    # Small (door, kiosk, signing) requests don't fingerprint the gathering.
    selected_ids = bindparam(None, ids, type_=ARRAY(col(WaiverSignature.id).type))

    def selected(column):
        return column == any_(selected_ids)

    participant_scope = (
        WaiverSignatureParticipant.tenant_id == tenant_id,
        WaiverSignatureParticipant.popup_id == popup_id,
    )
    signature_scope = (
        WaiverSignature.tenant_id == tenant_id,
        WaiverSignature.popup_id == popup_id,
    )
    members = col(WaiverSignature.sealed_attendee_ids)
    signature_candidates = (
        select(col(WaiverSignatureParticipant.signature_id).label("id"))
        .where(
            *participant_scope, selected(col(WaiverSignatureParticipant.attendee_id))
        )
        # Keep sealed membership even if the corresponding participant row
        # disappeared. The missing row then fails the execution proof.
        .union(
            select(WaiverSignature.id).where(
                *signature_scope, members.overlap(selected_ids)
            )
        )
        .cte("selected_executions")
        .prefix_with("MATERIALIZED")
    )
    native = db.exec(
        select(WaiverSignature, WaiverSignatureParticipant)
        .join(
            signature_candidates, col(WaiverSignature.id) == signature_candidates.c.id
        )
        .outerjoin(
            WaiverSignatureParticipant,
            col(WaiverSignatureParticipant.signature_id) == col(WaiverSignature.id),
        )
        .where(*signature_scope)
        .options(
            defer(col(WaiverSignature.signature_data), raiseload=True),
            defer(col(WaiverSignatureParticipant.child_signature_data), raiseload=True),
        )
        .order_by(WaiverSignature.id)
        .execution_options(populate_existing=True, yield_per=_BATCH)
    )
    _classify_rows(coverage, native, versions, boundary)
    return coverage


def resolve_coverage(
    db: Session,
    tenant_id: UUID,
    popup_id: UUID,
    *,
    attendee_ids: Collection[UUID] | None = None,
    candidates=None,
    policy: PublicationPolicy | None = None,
) -> Coverage:
    """Verify scoped evidence; without an ID filter resolve the whole gathering."""
    ids = attendee_ids if candidates is None else db.exec(candidates).all()
    if ids is not None and not ids:
        return Coverage()
    if policy is None:
        policy = publication_policy(db, tenant_id, popup_id)
    boundary, versions = policy.boundary, policy.versions
    if boundary.unverifiable:
        return Coverage(cutoff_unverifiable=True)
    if ids is None or len(ids) > _BATCH:
        coverage = _popup_native(db, tenant_id, popup_id, boundary, versions)
    else:
        coverage = _selected_native(
            db, tenant_id, popup_id, list(ids), boundary, versions
        )
    legacy_scope = (
        (_includes(col(WaiverLegacyRecord.matched_attendee_id), ids),)
        if ids is not None
        else (col(WaiverLegacyRecord.matched_attendee_id).is_not(None),)
    )

    for record in db.exec(
        select(WaiverLegacyRecord)
        .where(
            WaiverLegacyRecord.tenant_id == tenant_id,
            WaiverLegacyRecord.popup_id == popup_id,
            *legacy_scope,
            WaiverLegacyRecord.status == "legacy",
            col(WaiverLegacyRecord.matched_at).is_not(None),
            col(WaiverLegacyRecord.coverage_verified_at).is_not(None),
        )
        .options(defer(col(WaiverLegacyRecord.proposals), raiseload=True))
        .execution_options(yield_per=_BATCH)
    ):
        attendee_id = record.matched_attendee_id
        if not verify_legacy_approval(record):
            coverage.unverifiable.add(attendee_id)
            flag_evidence("legacy_approval_unverifiable", record.id)
        elif record.coverage_resign_cutoff == boundary.published_at:
            coverage.legacy.add(attendee_id)
        else:
            coverage.outdated.add(attendee_id)
    return coverage
