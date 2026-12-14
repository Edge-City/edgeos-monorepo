from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint
from sqlmodel import DateTime, Field

from app.api.waiver.models import _PopupWaiver, _scoped_fk


class WaiverKioskSession(_PopupWaiver, table=True):
    __tablename__ = "waiver_kiosk_sessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "popup_id"],
            ["popups.tenant_id", "popups.id"],
            name="fk_waiver_kiosk_session_popup",
            ondelete="CASCADE",
        ),
        UniqueConstraint(
            "tenant_id", "popup_id", "id", name="uq_waiver_kiosk_session_scope"
        ),
        Index(
            "ix_waiver_kiosk_session_expiry",
            "tenant_id",
            "popup_id",
            "issuer_user_id",
            "expires_at",
        ),
    )

    issuer_user_id: UUID = Field(foreign_key="users.id")
    token_digest: str = Field(max_length=64, unique=True)
    pin_salt: str = Field(max_length=32)
    pin_digest: str = Field(max_length=64)
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
    unlocked_until: datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )
    revoked_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    failed_pin_attempts: int = 0
    lookup_window_until: datetime | None = Field(
        default=None, sa_type=DateTime(timezone=True)
    )
    lookup_count: int = 0


class WaiverKioskGrant(_PopupWaiver, table=True):
    __tablename__ = "waiver_kiosk_grants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "popup_id", "attendee_id"],
            ["attendees.tenant_id", "attendees.popup_id", "attendees.id"],
            name="fk_waiver_kiosk_grant_attendee",
            ondelete="CASCADE",
        ),
        _scoped_fk(
            "version_id", "waiver_template_versions", "fk_waiver_kiosk_grant_version"
        ),
        ForeignKeyConstraint(
            ["tenant_id", "popup_id", "session_id"],
            [
                "waiver_kiosk_sessions.tenant_id",
                "waiver_kiosk_sessions.popup_id",
                "waiver_kiosk_sessions.id",
            ],
            name="fk_waiver_kiosk_grant_session",
            ondelete="CASCADE",
        ),
        # One outstanding handoff per session. Expired session cleanup cascades.
        UniqueConstraint("session_id", name="uq_waiver_kiosk_grant_session"),
        CheckConstraint(
            "failed_dob_attempts BETWEEN 0 AND 3",
            name="ck_waiver_kiosk_grant_failed_dob_attempts",
        ),
    )

    session_id: UUID
    attendee_id: UUID
    version_id: UUID
    content_sha256: str = Field(max_length=64)
    token_digest: str = Field(max_length=64, unique=True)
    expires_at: datetime = Field(sa_type=DateTime(timezone=True))
    consumed_at: datetime | None = Field(default=None, sa_type=DateTime(timezone=True))
    failed_dob_attempts: int = Field(
        default=0, sa_column_kwargs={"server_default": "0"}
    )
