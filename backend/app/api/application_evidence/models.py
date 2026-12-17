import uuid

from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Column, Field, SQLModel


class ApplicationEvidence(SQLModel, table=True):
    """One current, self-contained report per application, not a reviewer vote."""

    __tablename__ = "application_evidence"

    application_id: uuid.UUID = Field(
        foreign_key="applications.id", ondelete="CASCADE", primary_key=True
    )
    tenant_id: uuid.UUID = Field(
        foreign_key="tenants.id", ondelete="CASCADE", index=True
    )
    popup_id: uuid.UUID = Field(foreign_key="popups.id", ondelete="CASCADE", index=True)
    report: dict = Field(sa_column=Column(JSONB, nullable=False))
