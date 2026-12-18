import uuid
from collections.abc import Awaitable, Callable

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.routing import APIRoute
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.application_evidence.crud import find_for_reviewer
from app.api.application_evidence.schemas import ApplicationEvidenceContext
from app.core.dependencies.users import CurrentOperator, TenantSession


class _ReviewerRoute(APIRoute):
    """Make dependency denials indistinguishable from missing applications."""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def guarded(request: Request) -> Response:
            try:
                response = await handler(request)
            except StarletteHTTPException as exc:
                if exc.status_code not in (400, 401, 403, 404):
                    raise
                raise HTTPException(
                    404,
                    "Application evidence not found",
                    headers={"Cache-Control": "private, no-store"},
                ) from None
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return guarded


router = APIRouter(
    prefix="/applications", tags=["application-evidence"], route_class=_ReviewerRoute
)


@router.get("/{application_id}/evidence-context")
def get_evidence_context(
    application_id: uuid.UUID,
    popup_id: uuid.UUID,
    current_user: CurrentOperator,
    db: TenantSession,
) -> ApplicationEvidenceContext:
    """Read the current revision inputs for an authorized reviewer."""
    context = find_for_reviewer(db, application_id, popup_id, current_user.id)
    if context is None:
        raise HTTPException(404)
    return context
