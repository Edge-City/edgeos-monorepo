import json
import uuid
from datetime import UTC, date, datetime

from sqlalchemy import (
    FetchedValue,
    ForeignKeyConstraint,
    Index,
    Text,
    TypeDecorator,
    UniqueConstraint,
    cast,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.sql import type_coerce
from sqlmodel import DateTime, Field, SQLModel


def _legacy_json_integer(value: str) -> int:
    # Proposal scores are the only numbers in a serialized import.
    if len(value) > 2:
        raise ValueError("Invalid legacy JSON integer")
    return int(value)


class _LegacyJSONText(TypeDecorator):
    impl = Text
    cache_ok = True

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        try:
            return json.loads(value, parse_int=_legacy_json_integer)
        except (ValueError, RecursionError):
            # The review validator treats an unreadable column as malformed.
            return None


class _LegacyJSON(TypeDecorator):
    impl = JSONB
    cache_ok = True

    def column_expression(self, column):
        # Avoid driver-level JSON decoding: one malformed row must not fail a batch.
        return type_coerce(cast(column, Text), _LegacyJSONText())


def _popup_fk(name: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["tenant_id", "popup_id"], ["popups.tenant_id", "popups.id"], name=name
    )


def _scoped_fk(column: str, parent: str, name: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["tenant_id", "popup_id", column],
        [f"{parent}.tenant_id", f"{parent}.popup_id", f"{parent}.id"],
        name=name,
    )


def _human_fk(column: str, name: str) -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["tenant_id", column], ["humans.tenant_id", "humans.id"], name=name
    )


class _PopupWaiver(SQLModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True)
    tenant_id: uuid.UUID
    popup_id: uuid.UUID


class WaiverTemplate(_PopupWaiver, table=True):
    __tablename__ = "waiver_templates"
    __table_args__ = (
        _popup_fk("fk_waiver_template_popup"),
        UniqueConstraint("tenant_id", "popup_id", name="uq_waiver_template_popup"),
        UniqueConstraint(
            "tenant_id", "popup_id", "id", name="uq_waiver_template_scope"
        ),
    )

    title: str
    draft_content: dict = Field(sa_type=JSONB)
    majority_age: int = Field(default=18, sa_column_kwargs={"server_default": "18"})
    require_child_signature: bool = Field(
        default=False, sa_column_kwargs={"server_default": "false"}
    )
    photo_consent_enabled: bool = Field(
        default=False, sa_column_kwargs={"server_default": "false"}
    )


class WaiverTemplateVersion(_PopupWaiver, table=True):
    __tablename__ = "waiver_template_versions"
    __table_args__ = (
        _popup_fk("fk_waiver_version_popup"),
        _scoped_fk("template_id", "waiver_templates", "fk_waiver_version_template"),
        UniqueConstraint("tenant_id", "popup_id", "id", name="uq_waiver_version_scope"),
        UniqueConstraint(
            "template_id", "version_number", name="uq_waiver_version_number"
        ),
    )

    template_id: uuid.UUID
    version_number: int
    content: dict = Field(sa_type=JSONB)
    content_sha256: str = Field(max_length=64)
    published_by: uuid.UUID = Field(foreign_key="users.id")
    published_at: datetime = Field(sa_type=DateTime(timezone=True))
    requires_resign: bool = Field(
        default=False, sa_column_kwargs={"server_default": "false"}
    )
    publication_hmac: str = Field(max_length=64)
    publication_key_id: str = Field(max_length=128)


class WaiverSignature(_PopupWaiver, table=True):
    __tablename__ = "waiver_signatures"
    __table_args__ = (
        _popup_fk("fk_waiver_signature_popup"),
        _scoped_fk(
            "version_id", "waiver_template_versions", "fk_waiver_signature_version"
        ),
        _human_fk("signer_human_id", "fk_waiver_signature_human"),
        UniqueConstraint(
            "tenant_id", "popup_id", "id", name="uq_waiver_signature_scope"
        ),
        Index(
            "uq_waiver_submission",
            "tenant_id",
            "submission_sha256",
            unique=True,
            postgresql_where=text("void_hmac IS NULL"),
        ),
        Index("ix_waiver_signature_version", "tenant_id", "popup_id", "version_id"),
        Index(
            "ix_waiver_sealed_members", "sealed_attendee_ids", postgresql_using="gin"
        ),
    )

    version_id: uuid.UUID
    content_sha256: str = Field(max_length=64)
    source: str
    signer_human_id: uuid.UUID | None = None
    signer_user_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    signer_legal_name: str
    signer_email: str | None = None
    guardian_name: str | None = None
    guardian_phone: str | None = None
    guardian_attestation: bool = Field(
        default=False, sa_column_kwargs={"server_default": "false"}
    )
    esign_consent_at: datetime = Field(sa_type=DateTime(timezone=True))
    acknowledgments: dict = Field(sa_type=JSONB)
    ip: str | None = None
    user_agent: str | None = Field(default=None, sa_type=Text)
    signature_kind: str
    signature_data: str = Field(sa_type=Text)
    signature_sha256: str = Field(max_length=64)
    record_digest: str = Field(max_length=64)
    record_hmac: str = Field(max_length=64)
    hmac_key_id: str
    submission_sha256: str = Field(max_length=64)
    sealed_attendee_ids: list[uuid.UUID] = Field(sa_type=ARRAY(UUID))
    membership_hmac: str = Field(max_length=64)
    mark_storage_sha256: str = Field(max_length=64)
    proof_revision: uuid.UUID | None = Field(
        default=None,
        nullable=False,
        sa_column_kwargs={"server_default": FetchedValue()},
    )
    pdf_object_key: str | None = None
    pdf_sha256: str | None = Field(default=None, max_length=64)
    pdf_archive_hmac: str | None = Field(default=None, max_length=64)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"server_default": func.now()},
    )
    voided_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    void_reason: str | None = Field(default=None, sa_type=Text)
    void_hmac: str | None = Field(default=None, max_length=64)
    void_key_id: str | None = Field(default=None, max_length=128)
    void_actor_user_id: uuid.UUID | None = None


class WaiverSignatureParticipant(_PopupWaiver, table=True):
    __tablename__ = "waiver_signature_participants"
    __table_args__ = (
        _popup_fk("fk_waiver_participant_popup"),
        _scoped_fk(
            "signature_id", "waiver_signatures", "fk_waiver_participant_signature"
        ),
        _scoped_fk("attendee_id", "attendees", "fk_waiver_participant_attendee"),
        UniqueConstraint(
            "signature_id", "attendee_id", name="uq_waiver_signature_attendee"
        ),
        Index("ix_waiver_participant_attendee", "tenant_id", "popup_id", "attendee_id"),
    )

    signature_id: uuid.UUID
    attendee_id: uuid.UUID
    role: str
    legal_name: str
    date_of_birth: date
    age_at_signing: int
    photo_consent: bool | None = None
    child_signature_kind: str | None = None
    child_signature_data: str | None = Field(default=None, sa_type=Text)
    child_signature_sha256: str | None = Field(default=None, max_length=64)
    mark_storage_sha256: str | None = Field(default=None, max_length=64)
    proof_revision: uuid.UUID | None = Field(
        default=None,
        nullable=False,
        sa_column_kwargs={"server_default": FetchedValue()},
    )


class WaiverLegacyRecord(_PopupWaiver, table=True):
    __tablename__ = "waiver_legacy_records"
    __table_args__ = (
        _popup_fk("fk_waiver_legacy_popup"),
        _scoped_fk("matched_attendee_id", "attendees", "fk_waiver_legacy_attendee"),
        UniqueConstraint(
            "tenant_id",
            "popup_id",
            "source_waiver_id",
            "participant_key",
            name="uq_waiver_legacy_source_participant",
        ),
        Index(
            "ix_waiver_legacy_attendee", "tenant_id", "popup_id", "matched_attendee_id"
        ),
    )

    source_waiver_id: str
    participant_key: str = Field(max_length=64)
    source_data: dict = Field(sa_type=_LegacyJSON)
    proposals: list[dict] = Field(
        default_factory=list,
        sa_type=_LegacyJSON,
        sa_column_kwargs={"server_default": "[]"},
    )
    matched_attendee_id: uuid.UUID | None = None
    original_pdf_object_key: str | None = None
    original_pdf_sha256: str | None = Field(default=None, max_length=64)
    status: str = Field(default="legacy", sa_column_kwargs={"server_default": "legacy"})
    matched_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    coverage_verified_at: datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )
    coverage_hmac: str | None = Field(default=None, max_length=64)
    coverage_hmac_key_id: str | None = Field(default=None, max_length=128)
    coverage_approver_user_id: uuid.UUID | None = None
    coverage_resign_cutoff: datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )
    archive_hmac: str | None = Field(default=None, max_length=64)
    archive_hmac_key_id: str | None = None
    approval_revision: uuid.UUID | None = Field(
        default=None,
        nullable=False,
        sa_column_kwargs={
            "server_default": FetchedValue(),
            "server_onupdate": FetchedValue(),
        },
    )


class WaiverAuditEvent(_PopupWaiver, table=True):
    __tablename__ = "waiver_audit_events"
    __table_args__ = (
        _popup_fk("fk_waiver_audit_popup"),
        _human_fk("actor_human_id", "fk_waiver_audit_human"),
        Index(
            "ix_waiver_audit_event_entity",
            "tenant_id",
            "popup_id",
            "event",
            "entity_id",
            "created_at",
        ),
    )

    entity_type: str
    entity_id: uuid.UUID
    event: str
    actor_human_id: uuid.UUID | None = None
    actor_user_id: uuid.UUID | None = Field(default=None, foreign_key="users.id")
    ip: str | None = None
    event_metadata: dict = Field(sa_type=JSONB)
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(UTC),
        sa_type=DateTime(timezone=True),
        sa_column_kwargs={"server_default": func.now()},
    )
