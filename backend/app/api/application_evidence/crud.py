import uuid

from sqlalchemy import or_
from sqlmodel import Session, col, select

from app.api.application.models import Applications
from app.api.application.schemas import ApplicationStatus
from app.api.application_evidence.schemas import (
    ApplicationEvidenceContext,
    EvidenceHuman,
)
from app.api.human.models import Humans
from app.api.popup.models import Popups
from app.api.popup_reviewer.models import PopupReviewers
from app.api.sales_flow.models import SalesFlows
from app.api.sales_flow.schemas import SalesFlowReviewersMode


def find_for_reviewer(
    db: Session, application_id: uuid.UUID, popup_id: uuid.UUID, user_id: uuid.UUID
) -> ApplicationEvidenceContext | None:
    # Match submit_review: an override list is exclusive, even for admins.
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
        select(
            Applications.tenant_id,
            Applications.human_id,
            Applications.submitted_at,
            Applications.updated_at,
            Applications.custom_fields,
            Humans.first_name,
            Humans.last_name,
        )
        .select_from(Applications)
        .join(Humans, col(Humans.id) == Applications.human_id)
        .join(Popups, col(Popups.id) == Applications.popup_id)
        .join(SalesFlows, col(SalesFlows.id) == Applications.sales_flow_id)
        .where(
            Applications.id == application_id,
            Applications.popup_id == popup_id,
            Applications.status == ApplicationStatus.IN_REVIEW.value,
            Humans.tenant_id == Applications.tenant_id,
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
    row = db.exec(statement).one_or_none()
    if row is None:
        return None
    # The publisher sorts keys with JavaScript Array.sort (UTF-16 code units).
    fields = sorted(
        row.custom_fields.items(), key=lambda pair: pair[0].encode("utf-16be")
    )
    return ApplicationEvidenceContext(
        id=application_id,
        tenant_id=row.tenant_id,
        popup_id=popup_id,
        human_id=row.human_id,
        submitted_at=row.submitted_at,
        updated_at=row.updated_at,
        human=EvidenceHuman(first_name=row.first_name, last_name=row.last_name),
        custom_fields=fields,
    )
