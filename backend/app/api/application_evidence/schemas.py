import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class EvidenceHuman(BaseModel):
    first_name: str | None
    last_name: str | None


class ApplicationEvidenceContext(BaseModel):
    """Revision inputs only, serialized like the administrative applications list."""

    id: uuid.UUID
    tenant_id: uuid.UUID
    popup_id: uuid.UUID
    human_id: uuid.UUID
    submitted_at: datetime | None
    updated_at: datetime
    human: EvidenceHuman
    custom_fields: list[tuple[str, Any]]
