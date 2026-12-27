"""Apply waiver request limits before FastAPI parses a body."""

from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import HTTPException, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from starlette.types import Message

JSON_BODY_LIMIT = 2 * 1024 * 1024

WaiverConflictCode = Literal[
    "version_changed",
    "already_signed",
    "evidence_unverifiable",
    "draft_changed",
    "resign_unchanged",
    "review_changed",
    "guardian_required",
]


def waiver_conflict(
    code: WaiverConflictCode, message: str, *, status_code: int = 409
) -> HTTPException:
    return HTTPException(status_code, detail={"code": code, "message": message})


def _validation_issue(error: dict) -> dict:
    loc = error["loc"]
    # Dict keys and unexpected property names are user input, too.
    if error["type"] == "extra_forbidden":
        loc = loc[:-1]
    if len(loc) > 2 and tuple(loc[:2]) == ("body", "acknowledgments"):
        loc = loc[:2]
    return {"loc": loc, "type": error["type"], "msg": error["msg"]}


class WaiverRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()
        # Import consumes request.stream() itself with a separate multipart limit.
        has_parsed_body = self.body_field is not None

        async def handle(request: Request) -> Response:
            size = 0

            async def receive() -> Message:
                nonlocal size
                message = await request.receive()
                if message["type"] == "http.request":
                    size += len(message.get("body", b""))
                    if size > JSON_BODY_LIMIT:
                        raise HTTPException(413, "Waiver request is too large.")
                return message

            try:
                if has_parsed_body:
                    length = request.headers.get("content-length", "")
                    if length.isdecimal() and (
                        len(length) > 12 or int(length) > JSON_BODY_LIMIT
                    ):
                        raise HTTPException(413, "Waiver request is too large.")
                    response = await handler(Request(request.scope, receive=receive))
                else:
                    response = await handler(request)
            except RequestValidationError as exc:
                response = JSONResponse(
                    status_code=422,
                    content={
                        "detail": [_validation_issue(error) for error in exc.errors()]
                    },
                )
            except HTTPException as exc:
                response = await http_exception_handler(request, exc)
            response.headers["Cache-Control"] = "private, no-store"
            return response

        return handle
