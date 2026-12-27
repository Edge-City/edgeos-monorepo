from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)


def _visible_text(value: str) -> str:
    if not value.strip() or any(ord(c) < 32 and c not in "\n\r\t" for c in value):
        raise ValueError("Text must be nonblank and contain no control characters.")
    return value


class WaiverInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WaiverRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)


WaiverKey = Annotated[
    str, StringConstraints(min_length=1, max_length=64, pattern=r"^[a-zA-Z0-9_-]+$")
]
NameText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=255,
        pattern=r"^[^\x00-\x1f\x7f]+$",
    ),
]
HeadingText = Annotated[
    str, StringConstraints(max_length=255), AfterValidator(_visible_text)
]
LegalText = Annotated[
    str, StringConstraints(max_length=12_000), AfterValidator(_visible_text)
]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]


class WaiverClause(WaiverInput):
    id: WaiverKey
    heading: HeadingText
    body: LegalText


class WaiverAcknowledgment(WaiverInput):
    id: WaiverKey
    text: LegalText


class WaiverContent(WaiverInput):
    title: HeadingText
    intro: LegalText
    clauses: list[WaiverClause] = Field(min_length=1, max_length=30)
    closing: LegalText
    esign_notice: LegalText
    guardian_notice: LegalText
    photo_prompt: LegalText | None = None
    required_acknowledgments: list[WaiverAcknowledgment] = Field(
        default_factory=list, max_length=20
    )
    pending_counsel_review: bool = False

    @model_validator(mode="after")
    def validate_content(self) -> Self:
        for entries in (self.clauses, self.required_acknowledgments):
            if len({entry.id for entry in entries}) != len(entries):
                raise ValueError(
                    "Clause and acknowledgment IDs must be unique in their lists."
                )
        texts = [
            self.intro,
            self.closing,
            self.esign_notice,
            self.guardian_notice,
            self.photo_prompt or "",
        ]
        if (
            sum(map(len, texts))
            + sum(len(c.body) for c in self.clauses)
            + sum(len(a.text) for a in self.required_acknowledgments)
            > 120_000
        ):
            raise ValueError("The waiver text is too long.")
        return self


class WaiverSettings(WaiverInput):
    majority_age: int = Field(default=18, ge=13, le=25)
    require_child_signature: bool = False
    photo_consent_enabled: bool = False


class WaiverTemplateWrite(WaiverInput):
    content: WaiverContent
    settings: WaiverSettings = Field(default_factory=WaiverSettings)

    @model_validator(mode="after")
    def validate_photo_prompt(self) -> Self:
        if self.settings.photo_consent_enabled and self.content.photo_prompt is None:
            raise ValueError(
                "A photo consent prompt is required when photo consent is enabled."
            )
        return self


class WaiverTemplatePublic(WaiverRead):
    id: UUID
    popup_id: UUID
    title: str
    draft_content: WaiverContent
    draft_sha256: Sha256
    current_published_version_id: UUID | None
    majority_age: int
    require_child_signature: bool
    photo_consent_enabled: bool


class WaiverVersionContent(WaiverContent):
    settings: WaiverSettings


class WaiverVersionSummary(WaiverRead):
    id: UUID
    version_number: int
    content_sha256: Sha256
    published_at: datetime
    requires_resign: bool


class WaiverVersionPublic(WaiverVersionSummary):
    content: WaiverVersionContent


class WaiverPopupConfig(BaseModel):
    waivers_enabled: bool
    published_version: WaiverVersionSummary | None


class WaiverPublish(WaiverInput):
    expected_draft_sha256: Sha256
    requires_resign: StrictBool = False


class WaiverStatus(StrEnum):
    SIGNED = "signed"
    LEGACY = "legacy"
    UNVERIFIABLE = "unverifiable"
    OUTDATED = "outdated"
    MISSING = "missing"


class WaiverParticipantRole(StrEnum):
    SELF = "self"
    MINOR = "minor"


class WaiverSource(StrEnum):
    PORTAL = "portal"
    KIOSK = "kiosk"
    STAFF_ASSISTED = "staff_assisted"
    IMPORT = "import"


class WaiverSignatureKind(StrEnum):
    TYPED = "typed"
    DRAWN = "drawn"


class WaiverAttendeeStatus(BaseModel):
    attendee_id: UUID
    status: WaiverStatus
    required: bool


class _WaiverStaffAttendeeStatus(WaiverAttendeeStatus):
    name: str
    category: str | None
    is_minor: bool | None


class WaiverDoorStatus(_WaiverStaffAttendeeStatus):
    staff_review_required: bool


RosterSearchText = Annotated[
    str, StringConstraints(max_length=255, pattern=r"^[^\x00]*$")
]


class WaiverRosterSearch(WaiverInput):
    search: RosterSearchText | None = None
    status: WaiverStatus | None = None
    required: bool | None = None
    category: (
        Annotated[str, StringConstraints(max_length=64, pattern=r"^[^\x00]*$")] | None
    ) = None
    is_minor: bool | None = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)


class WaiverRosterExport(WaiverRosterSearch):
    limit: int = Field(default=200, ge=1, le=200)


class WaiverKioskAttendee(BaseModel):
    attendee_id: UUID
    name: str
    category: str | None
    status: WaiverStatus
    staff_review_required: bool


class WaiverOutdatedReason(StrEnum):
    REQUIRES_RESIGN = "requires_resign"


class WaiverInPersonReason(StrEnum):
    LINKED_MINOR = "linked_minor"
    UNKNOWN_BASIS = "unknown_basis"
    STAFF_REVIEW = "staff_review"


class WaiverPortalAttendee(WaiverAttendeeStatus):
    name: str
    role: WaiverParticipantRole
    dob_known: bool = False
    outdated_reason: WaiverOutdatedReason | None = None


class WaiverInPersonAttendee(BaseModel):
    name: str
    reason: WaiverInPersonReason


class WaiverPortalStatus(BaseModel):
    version: WaiverVersionPublic | None
    attendees: list[WaiverPortalAttendee]
    in_person_attendees: list[WaiverInPersonAttendee] = Field(default_factory=list)


class WaiverMark(WaiverInput):
    kind: WaiverSignatureKind
    # Leave room for base64 expansion. The PNG decoder enforces the byte limit.
    data: str = Field(min_length=1, max_length=350_000)


class _WaiverParticipantFields(WaiverInput):
    attendee_id: UUID
    legal_name: NameText
    photo_consent: StrictBool | None = None
    child_signature: WaiverMark | None = None


class WaiverParticipantInput(_WaiverParticipantFields):
    date_of_birth: date


class WaiverPortalParticipantInput(_WaiverParticipantFields):
    date_of_birth: date | None = None


class _WaiverSignFields[
    Participant: (WaiverParticipantInput, WaiverPortalParticipantInput)
](WaiverInput):
    version_id: UUID
    content_sha256: Sha256
    signer_legal_name: NameText
    guardian_name: NameText | None = None
    guardian_phone: Annotated[NameText, StringConstraints(max_length=64)] | None = None
    guardian_attestation: StrictBool = False
    esign_consent: StrictBool
    signature: WaiverMark
    acknowledgments: dict[WaiverKey, StrictBool] = Field(
        default_factory=dict, max_length=20
    )
    participants: list[Participant] = Field(min_length=1, max_length=13)

    @model_validator(mode="after")
    def validate_signing_request(self) -> Self:
        if not self.esign_consent:
            raise ValueError("Electronic signature consent is required.")
        if len({entry.attendee_id for entry in self.participants}) != len(
            self.participants
        ):
            raise ValueError("List each attendee only once.")
        return self


class WaiverSign(_WaiverSignFields[WaiverParticipantInput]):
    pass


class WaiverPortalSign(_WaiverSignFields[WaiverPortalParticipantInput]):
    pass


class WaiverEvidenceState(StrEnum):
    VALID = "valid"
    VOIDED = "voided"
    UNVERIFIABLE = "unverifiable"
    SUPERSEDED = "superseded"


class WaiverSignatureSummary(WaiverRead):
    id: UUID
    popup_id: UUID
    version_id: UUID
    created_at: datetime
    evidence_state: WaiverEvidenceState
    voided_at: datetime | None
    pdf_ready: bool


class WaiverRosterEntry(_WaiverStaffAttendeeStatus):
    email: str | None
    last_reminded_at: datetime | None


class WaiverRoster(BaseModel):
    results: list[WaiverRosterEntry]
    total: int


class WaiverParticipantDetail(WaiverRead):
    attendee_id: UUID
    role: WaiverParticipantRole
    legal_name: str
    date_of_birth: date
    age_at_signing: int
    photo_consent: bool | None
    child_signature_kind: WaiverSignatureKind | None
    child_signature_sha256: Sha256 | None


class WaiverSignatureDetail(WaiverSignatureSummary):
    source: WaiverSource
    signer_human_id: UUID | None
    signer_user_id: UUID | None
    signer_legal_name: str
    signer_email: str | None
    guardian_name: str | None
    guardian_phone: str | None
    guardian_attestation: bool
    esign_consent_at: datetime
    acknowledgments: dict[str, bool]
    content_sha256: Sha256
    signature_kind: WaiverSignatureKind
    signature_sha256: Sha256
    record_digest: Sha256
    record_hmac: Sha256
    hmac_key_id: str
    pdf_sha256: Sha256 | None
    void_reason: str | None
    participants: list[WaiverParticipantDetail]


class WaiverVoid(WaiverInput):
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, max_length=1000),
        AfterValidator(_visible_text),
    ]


class WaiverReminderResult(StrEnum):
    SENT = "sent"
    NOT_REQUIRED = "not_required"
    RECENTLY_SENT = "recently_sent"
    NO_EMAIL = "no_email"
    NOT_SENT = "not_sent"


class WaiverReminderOutcome(BaseModel):
    attendee_id: UUID
    result: WaiverReminderResult
    last_reminded_at: datetime | None


class WaiverKioskReceipt(BaseModel):
    id: UUID
    status: WaiverStatus
