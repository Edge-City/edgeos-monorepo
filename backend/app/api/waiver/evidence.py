"""Canonical, independently verifiable evidence for a waiver execution."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import struct
from datetime import UTC, datetime
from io import BytesIO
from typing import TYPE_CHECKING, Any

from PIL import Image

from app.core.config import settings

if TYPE_CHECKING:
    from uuid import UUID

    from app.api.waiver.models import (
        WaiverLegacyRecord,
        WaiverSignature,
        WaiverSignatureParticipant,
        WaiverTemplateVersion,
    )

_MAX_PNG_BYTES = 256 * 1024
_MAX_PNG_DIMENSION = 2048
_MAX_PNG_PIXELS = 1024 * 1024
_MAX_PNG_BASE64 = 4 * ((_MAX_PNG_BYTES + 2) // 3)


def canonical_json(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value)).hexdigest()


def _png_bytes(data: str) -> bytes:
    if len(data) > _MAX_PNG_BASE64:
        raise ValueError("Signature image is too large")
    try:
        raw = base64.b64decode(data, validate=True)
    except ValueError:
        raise ValueError("Invalid signature image") from None
    if len(raw) > _MAX_PNG_BYTES:
        raise ValueError("Signature image is too large")
    if base64.b64encode(raw).decode("ascii") != data:
        raise ValueError("Invalid signature image")
    return raw


def _typed_signature(data: str) -> str:
    data = data.strip()
    if not data or len(data) > 255 or not data.isprintable():
        raise ValueError("Enter a typed signature of 1–255 characters on one line")
    return data


def normalize_signature(kind: str, data: str) -> tuple[str, str]:
    """Return trimmed text or a metadata-free PNG, with a hash of its bytes."""
    if kind == "typed":
        typed = _typed_signature(data)
        return typed, hashlib.sha256(typed.encode("utf-8")).hexdigest()
    if kind != "drawn":
        raise ValueError("Invalid signature type")

    raw = _png_bytes(data)
    output = BytesIO()
    try:
        with Image.open(BytesIO(raw), formats=("PNG",)) as image:
            width, height = image.size
            if (
                max(width, height) > _MAX_PNG_DIMENSION
                or width * height > _MAX_PNG_PIXELS
            ):
                raise ValueError("Signature image dimensions are too large")
            if getattr(image, "is_animated", False):
                raise ValueError("Signature image must be a single frame")
            image.verify()
        with Image.open(BytesIO(raw), formats=("PNG",)) as image:
            image.load()
            # Rasterize so metadata, hidden chunks and trailing bytes are not retained.
            with image.convert("RGBA") as raster:
                raster.info.clear()
                raster.save(output, format="PNG")
    except (
        OSError,
        SyntaxError,
        EOFError,
        ValueError,
        struct.error,
        Image.DecompressionBombError,
    ):
        raise ValueError("Invalid signature image") from None

    png = output.getvalue()
    if len(png) > _MAX_PNG_BYTES:
        raise ValueError("Signature image is too large")
    return base64.b64encode(png).decode("ascii"), hashlib.sha256(png).hexdigest()


def _utc_timestamp(value: datetime) -> str:
    if value.utcoffset() is None:
        raise ValueError("Waiver evidence requires a timezone-aware timestamp")
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _record_digest(
    signature: WaiverSignature,
    participants: list[WaiverSignatureParticipant],
    key_id: str,
) -> str:
    # Version the digest format independently of the published legal content.
    # PDFs and voids are managed after execution, so they are not in this seal.
    return canonical_sha256(
        {
            "format": "edgeos-waiver-execution-v3",
            "guardian_attestation": signature.guardian_attestation,
            "submission_sha256": signature.submission_sha256,
            "sealed_attendee_ids": [str(id_) for id_ in signature.sealed_attendee_ids],
            "mark_storage_sha256": signature.mark_storage_sha256,
            "hmac_key_id": key_id,
            "id": str(signature.id),
            "tenant_id": str(signature.tenant_id),
            "popup_id": str(signature.popup_id),
            "version_id": str(signature.version_id),
            "content_sha256": signature.content_sha256,
            "source": signature.source,
            "signer_human_id": str(signature.signer_human_id)
            if signature.signer_human_id
            else None,
            "signer_user_id": str(signature.signer_user_id)
            if signature.signer_user_id
            else None,
            "signer_legal_name": signature.signer_legal_name,
            "signer_email": signature.signer_email,
            "guardian_name": signature.guardian_name,
            "guardian_phone": signature.guardian_phone,
            "esign_consent_at": _utc_timestamp(signature.esign_consent_at),
            "acknowledgments": signature.acknowledgments,
            "ip": signature.ip,
            "user_agent": signature.user_agent,
            "signature_kind": signature.signature_kind,
            "signature_sha256": signature.signature_sha256,
            "created_at": _utc_timestamp(signature.created_at),
            "participants": [
                {
                    "id": str(participant.id),
                    "tenant_id": str(participant.tenant_id),
                    "popup_id": str(participant.popup_id),
                    "signature_id": str(participant.signature_id),
                    "attendee_id": str(participant.attendee_id),
                    "role": participant.role,
                    "legal_name": participant.legal_name,
                    "date_of_birth": participant.date_of_birth.isoformat(),
                    "age_at_signing": participant.age_at_signing,
                    "photo_consent": participant.photo_consent,
                    "child_signature_kind": participant.child_signature_kind,
                    "child_signature_sha256": participant.child_signature_sha256,
                    "mark_storage_sha256": participant.mark_storage_sha256,
                }
                for participant in sorted(participants, key=lambda p: p.attendee_id)
            ],
        }
    )


def _key_bytes(key_id: str | None) -> bytes | None:
    secret = settings.WAIVER_HMAC_KEYS.get(key_id) if key_id else None
    if secret is None:
        return None
    key = secret.get_secret_value().encode("utf-8")
    return key if len(key) >= 32 else None


def _active_key() -> tuple[str, bytes]:
    key_id = settings.WAIVER_HMAC_ACTIVE_KEY_ID
    key = _key_bytes(key_id)
    if not key_id or key is None:
        raise RuntimeError("Waiver signing key is not configured")
    return key_id, key


def _publication_json(version: WaiverTemplateVersion, key_id: str) -> bytes:
    return canonical_json(
        {
            "format": "edgeos-waiver-publication-v1",
            "key_id": key_id,
            "id": str(version.id),
            "tenant_id": str(version.tenant_id),
            "popup_id": str(version.popup_id),
            "template_id": str(version.template_id),
            "version_number": version.version_number,
            "content_sha256": version.content_sha256,
            "settings": version.content["settings"],
            "requires_resign": version.requires_resign,
            "published_by": str(version.published_by),
            "published_at": _utc_timestamp(version.published_at),
        }
    )


def seal_publication(version: WaiverTemplateVersion) -> None:
    key_id, key = _active_key()
    version.publication_key_id = key_id
    version.publication_hmac = hmac.digest(
        key, _publication_json(version, key_id), "sha256"
    ).hex()


def verify_publication(version: WaiverTemplateVersion) -> bool:
    key = _key_bytes(version.publication_key_id)
    if key is None or not version.publication_hmac:
        return False
    try:
        if canonical_sha256(version.content) != version.content_sha256:
            return False
        expected = hmac.digest(
            key, _publication_json(version, version.publication_key_id), "sha256"
        ).hex()
        return hmac.compare_digest(expected.encode(), version.publication_hmac.encode())
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _text_sha256(value: str | None) -> str | None:
    return (
        hashlib.sha256(value.encode("utf-8")).hexdigest() if value is not None else None
    )


def _void_json(signature: WaiverSignature, key_id: str) -> bytes:
    return canonical_json(
        {
            "format": "edgeos-waiver-void-v1",
            "key_id": key_id,
            "tenant_id": str(signature.tenant_id),
            "popup_id": str(signature.popup_id),
            "execution_id": str(signature.id),
            "execution_hmac": signature.record_hmac,
            "reason_sha256": _text_sha256(signature.void_reason),
            "actor_user_id": str(signature.void_actor_user_id),
            "voided_at": _utc_timestamp(signature.voided_at),
        }
    )


def seal_void(
    signature: WaiverSignature, reason: str, actor_user_id: UUID, now: datetime
) -> None:
    key_id, key = _active_key()
    signature.voided_at = now
    signature.void_reason = reason
    signature.void_actor_user_id = actor_user_id
    signature.void_key_id = key_id
    signature.void_hmac = hmac.digest(
        key, _void_json(signature, key_id), "sha256"
    ).hex()


def verify_void(signature: WaiverSignature) -> bool:
    key = _key_bytes(signature.void_key_id)
    if (
        key is None
        or not signature.void_hmac
        or signature.voided_at is None
        or signature.void_reason is None
        or signature.void_actor_user_id is None
    ):
        return False
    try:
        expected = hmac.digest(
            key, _void_json(signature, signature.void_key_id), "sha256"
        ).hex()
        return hmac.compare_digest(expected.encode(), signature.void_hmac.encode())
    except (AttributeError, TypeError, ValueError):
        return False


def archive_hmac(signature: WaiverSignature, key: str, digest: str) -> str:
    secret = _key_bytes(signature.hmac_key_id)
    if secret is None:
        raise ValueError("Waiver archive key is not configured")
    return hmac.digest(
        secret,
        canonical_json(
            {
                "format": "edgeos-waiver-archive-v1",
                "tenant_id": str(signature.tenant_id),
                "popup_id": str(signature.popup_id),
                "signature_id": str(signature.id),
                "execution_hmac": signature.record_hmac,
                "object_key": key,
                "sha256": digest,
            }
        ),
        "sha256",
    ).hex()


def legacy_archive_hmac(
    record: WaiverLegacyRecord, key_id: str, object_key: str, digest: str
) -> str:
    key = _key_bytes(key_id)
    if key is None:
        raise ValueError("Legacy waiver archive key is unavailable")
    return hmac.digest(
        key,
        canonical_json(
            {
                "format": "edgeos-legacy-archive-v1",
                "key_id": key_id,
                "tenant_id": str(record.tenant_id),
                "popup_id": str(record.popup_id),
                "record_id": str(record.id),
                "source_waiver_id": record.source_waiver_id,
                "participant_key": record.participant_key,
                "source_data": record.source_data,
                "object_key": object_key,
                "pdf_sha256": digest,
            }
        ),
        "sha256",
    ).hex()


def verify_legacy_archive(record: WaiverLegacyRecord) -> bool:
    key_id = record.archive_hmac_key_id
    object_key = record.original_pdf_object_key
    digest = record.original_pdf_sha256
    if not key_id or not record.archive_hmac or not object_key or not digest:
        return False
    try:
        expected = legacy_archive_hmac(record, key_id, object_key, digest)
        return hmac.compare_digest(expected.encode(), record.archive_hmac.encode())
    except (TypeError, ValueError):
        return False


def legacy_approval_hmac(record: WaiverLegacyRecord, key_id: str) -> str:
    key = _key_bytes(key_id)
    if key is None or record.coverage_verified_at is None:
        raise ValueError("Legacy waiver approval key or timestamp is unavailable")
    return hmac.digest(
        key,
        canonical_json(
            {
                "format": "edgeos-waiver-legacy-approval-v1",
                "key_id": key_id,
                "tenant_id": str(record.tenant_id),
                "popup_id": str(record.popup_id),
                "record_id": str(record.id),
                "attendee_id": str(record.matched_attendee_id),
                "pdf_sha256": record.original_pdf_sha256,
                "archive_hmac": record.archive_hmac,
                "approved_at": _utc_timestamp(record.coverage_verified_at),
                "approver_user_id": str(record.coverage_approver_user_id),
                "resign_cutoff": (
                    _utc_timestamp(record.coverage_resign_cutoff)
                    if record.coverage_resign_cutoff is not None
                    else None
                ),
            }
        ),
        "sha256",
    ).hex()


def verify_legacy_approval(record: WaiverLegacyRecord) -> bool:
    if (
        record.status != "legacy"
        or record.matched_attendee_id is None
        or record.matched_at is None
        or not record.original_pdf_sha256
        or not record.archive_hmac
        or record.coverage_approver_user_id is None
        or not record.coverage_hmac_key_id
        or not record.coverage_hmac
    ):
        return False
    try:
        expected = legacy_approval_hmac(record, record.coverage_hmac_key_id)
        return hmac.compare_digest(
            expected.encode(), record.coverage_hmac.encode()
        ) and verify_legacy_archive(record)
    except (TypeError, ValueError):
        return False


def _membership_hmac(signature: WaiverSignature, key_id: str, key: bytes) -> str:
    return hmac.digest(
        key,
        canonical_json(
            {
                "format": "edgeos-waiver-membership-v1",
                "key_id": key_id,
                "tenant_id": str(signature.tenant_id),
                "popup_id": str(signature.popup_id),
                "execution_id": str(signature.id),
                "execution_hmac": signature.record_hmac,
                "attendee_ids": [str(id_) for id_ in signature.sealed_attendee_ids],
            }
        ),
        "sha256",
    ).hex()


def verify_membership(signature: WaiverSignature) -> bool:
    """Authenticate the membership independently of the participant rows."""
    key = _key_bytes(signature.hmac_key_id)
    if not key or not signature.sealed_attendee_ids or not signature.membership_hmac:
        return False
    try:
        expected = _membership_hmac(signature, signature.hmac_key_id, key)
        return hmac.compare_digest(
            expected.encode(), signature.membership_hmac.encode()
        )
    except (AttributeError, TypeError, ValueError):
        return False


def seal_execution(
    signature: WaiverSignature, participants: list[WaiverSignatureParticipant]
) -> None:
    key_id, key = _active_key()
    signature.sealed_attendee_ids = sorted(p.attendee_id for p in participants)
    signature.mark_storage_sha256 = hashlib.sha256(
        signature.signature_data.encode()
    ).hexdigest()
    for participant in participants:
        participant.mark_storage_sha256 = _text_sha256(participant.child_signature_data)
    digest = _record_digest(signature, participants, key_id)
    signature.record_digest = digest
    signature.record_hmac = hmac.digest(key, bytes.fromhex(digest), "sha256").hex()
    signature.hmac_key_id = key_id
    signature.membership_hmac = _membership_hmac(signature, key_id, key)


def _matches_payload_hash(
    kind: str | None, data: str | None, digest: str | None
) -> bool:
    if kind is None or data is None or digest is None:
        return kind is None and data is None and digest is None
    if kind == "typed" and _typed_signature(data) == data:
        payload = data.encode("utf-8")
    elif kind == "drawn":
        # Verify the archived bytes, not a re-encoding dependent on Pillow's version.
        payload = _png_bytes(data)
    else:
        return False
    return hmac.compare_digest(hashlib.sha256(payload).hexdigest(), digest)


def verify_execution_metadata(
    signature: WaiverSignature, participants: list[WaiverSignatureParticipant]
) -> bool:
    """Verify the manifest using only digests maintained when marks are written."""
    try:
        key = _key_bytes(signature.hmac_key_id)
        if key is None:
            return False
        if signature.sealed_attendee_ids != sorted(p.attendee_id for p in participants):
            return False
        digest = _record_digest(signature, participants, signature.hmac_key_id)
        expected_hmac = hmac.digest(key, bytes.fromhex(digest), "sha256").hex()
        return hmac.compare_digest(
            digest.encode(), signature.record_digest.encode()
        ) & hmac.compare_digest(expected_hmac.encode(), signature.record_hmac.encode())
    except (AttributeError, TypeError, ValueError):
        return False


def verify_execution(
    signature: WaiverSignature, participants: list[WaiverSignatureParticipant]
) -> bool:
    if not verify_membership(signature) or not verify_execution_metadata(
        signature, participants
    ):
        return False
    try:
        return _matches_payload_hash(
            signature.signature_kind,
            signature.signature_data,
            signature.signature_sha256,
        ) and all(
            _matches_payload_hash(
                participant.child_signature_kind,
                participant.child_signature_data,
                participant.child_signature_sha256,
            )
            for participant in participants
        )
    except (AttributeError, TypeError, ValueError):
        return False
