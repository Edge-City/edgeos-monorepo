import uuid
from collections.abc import Mapping

from sqlalchemy import and_, or_
from sqlmodel import Session, col, select

from app.api.application.models import Applications
from app.api.application.schemas import ApplicationStatus
from app.api.application_evidence.models import ApplicationEvidence
from app.api.popup.models import Popups
from app.api.popup_reviewer.models import PopupReviewers
from app.api.sales_flow.models import SalesFlows
from app.api.sales_flow.schemas import SalesFlowReviewersMode


def find_for_reviewer(
    db: Session, application_id: uuid.UUID, popup_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[uuid.UUID, Mapping | None] | None:
    """One snapshot: distinguish an eligible application without a report from no access."""
    # Match submit_review: an override list is exclusive, inherited lists are not.
    assigned = (
        select(PopupReviewers.id)
        .where(
            PopupReviewers.user_id == user_id,
            PopupReviewers.popup_id == popup_id,
            PopupReviewers.tenant_id == Applications.tenant_id,
            PopupReviewers.sales_flow_id == Applications.sales_flow_id,
        )
        .exists()
    )
    statement = (
        select(Applications.id, ApplicationEvidence.report)
        .select_from(Applications)
        .join(Popups, col(Popups.id) == Applications.popup_id)
        .join(SalesFlows, col(SalesFlows.id) == Applications.sales_flow_id)
        .outerjoin(
            ApplicationEvidence,
            and_(
                col(ApplicationEvidence.application_id) == Applications.id,
                col(ApplicationEvidence.tenant_id) == Applications.tenant_id,
                col(ApplicationEvidence.popup_id) == Applications.popup_id,
            ),
        )
        .where(
            Applications.id == application_id,
            Applications.popup_id == popup_id,
            Applications.status != ApplicationStatus.DRAFT.value,
            Popups.tenant_id == Applications.tenant_id,
            col(Popups.application_ai_evidence_enabled).is_(True),
            SalesFlows.tenant_id == Applications.tenant_id,
            SalesFlows.popup_id == popup_id,
            or_(
                col(SalesFlows.reviewers_mode) == SalesFlowReviewersMode.inherit,
                assigned,
            ),
        )
    )
    return db.exec(statement).one_or_none()
