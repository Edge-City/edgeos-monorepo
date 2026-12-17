import uuid

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import ValidationError

from app.api.application_evidence.crud import find_for_reviewer
from app.api.application_evidence.schemas import ApplicationEvidencePublic
from app.core.dependencies.users import CurrentOperator, TenantSession

router = APIRouter(prefix="/applications", tags=["application-evidence"])


@router.get("/{application_id}/ai-evidence")
def get_application_evidence(
    application_id: uuid.UUID,
    popup_id: uuid.UUID,
    current_user: CurrentOperator,
    db: TenantSession,
    response: Response,
) -> ApplicationEvidencePublic | None:
    """Read the current reviewer report, or null if none has been supplied."""
    result = find_for_reviewer(db, application_id, popup_id, current_user.id)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Application evidence not found")

    response.headers["Cache-Control"] = "private, no-store"
    _, report = result
    if report is None:
        return None
    try:
        return ApplicationEvidencePublic.model_validate(report)
    except ValidationError:
        # Do not log a validation exception containing private report text.
        raise HTTPException(
            status.HTTP_500_INTERNAL_SERVER_ERROR, "Invalid evidence report"
        ) from None
