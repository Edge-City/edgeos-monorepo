"""Keep waiver evidence out of Sentry, including SDK-generated envelope metadata."""

import logging
import re
from contextvars import ContextVar
from urllib.parse import unquote, urlsplit

from sentry_sdk.types import Event, Hint, Log, SamplingContext
from starlette.types import ASGIApp, Receive, Scope, Send

from app.core.config import settings

_PREFIX = f"{settings.API_V1_STR}/waivers"
_CHECK_IN_OPTIONS_PATH = re.compile(
    rf"{re.escape(settings.API_V1_STR)}/check-ins/my/[^/]+/options/?$"
)
_SCANNER_PATH = re.compile(
    rf"{re.escape(settings.API_V1_STR)}/attendees/check-in/[^/]+/?$"
)
_IN_WAIVER_REQUEST: ContextVar[bool] = ContextVar("in_waiver_request", default=False)
_EVENT_FIELDS = frozenset(
    {"event_id", "timestamp", "platform", "level", "environment", "release", "sdk"}
)
_FRAME_FIELDS = frozenset({"filename", "function", "module", "lineno", "in_app"})


def _is_waiver_path(path: str) -> bool:
    # A proxy may prepend a mount path ahead of the API prefix.
    return (
        path.endswith(_PREFIX)
        or f"{_PREFIX}/" in path
        or _CHECK_IN_OPTIONS_PATH.search(path) is not None
        or _SCANNER_PATH.search(path) is not None
    )


def _is_waiver_event(event: Event) -> bool:
    # Unhandled errors are captured outside the application middleware, after the
    # context marker has reset. Sentry's ASGI processor still adds the request URL.
    url = (event.get("request") or {}).get("url", "")
    return _IN_WAIVER_REQUEST.get() or _is_waiver_path(unquote(urlsplit(url).path))


def scrub_waiver_event(event: Event, hint: Hint) -> Event:
    if not _is_waiver_event(event):
        return event

    # Keep diagnostic locations and types, not exception messages, context lines,
    # locals, bodies, queries, breadcrumbs, headers, or trace sampling baggage.
    clean = {key: value for key, value in event.items() if key in _EVENT_FIELDS}
    clean["request"] = {"url": _PREFIX}
    exceptions = (event.get("exception") or {}).get("values", [])
    if exceptions:
        clean["exception"] = {
            "values": [
                {
                    "type": exception.get("type"),
                    "module": exception.get("module"),
                    "stacktrace": {
                        "frames": [
                            {k: v for k, v in frame.items() if k in _FRAME_FIELDS}
                            for frame in (exception.get("stacktrace") or {}).get(
                                "frames", []
                            )
                        ]
                    },
                }
                for exception in exceptions
            ]
        }
    hint.pop("attachments", None)
    return clean


def sample_request_traces(context: SamplingContext) -> float | bool:
    scope = context.get("asgi_scope") or {}
    if _is_waiver_path(scope.get("path", "")):
        return False
    parent_sampled = context.get("parent_sampled")
    if parent_sampled is not None:
        return parent_sampled
    return settings.SENTRY_TRACES_SAMPLE_RATE


def drop_waiver_transaction(event: Event, _hint: Hint) -> Event | None:
    # Also cover transactions started manually during a waiver request.
    return None if _is_waiver_event(event) else event


def drop_waiver_log(log: Log, _hint: Hint) -> Log | None:
    return None if _IN_WAIVER_REQUEST.get() else log


class WaiverAccessLogFilter(logging.Filter):
    """Remove waiver queries and scanner ticket codes from Uvicorn access logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(args[2], str):
            path, separator, _ = args[2].partition("?")
            decoded = unquote(path)
            if _SCANNER_PATH.search(decoded):
                path = f"{settings.API_V1_STR}/attendees/check-in/{{code}}"
            elif not separator or not _is_waiver_path(decoded):
                return True
            record.args = (args[0], args[1], path, args[3], args[4])
        return True


class WaiverServerErrorFilter(logging.Filter):
    """Keep Uvicorn's duplicate ASGI exception log from exporting raw errors."""

    def filter(self, record: logging.LogRecord) -> bool:
        traceback = record.exc_info[2] if record.exc_info else None
        handler_code = WaiverTelemetryMiddleware._handle_waiver.__code__
        while traceback is not None:
            if traceback.tb_frame.f_code is handler_code:
                record.exc_info = None
                record.exc_text = None
                break
            traceback = traceback.tb_next
        return True


class WaiverTelemetryMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not _is_waiver_path(scope["path"]):
            await self.app(scope, receive, send)
            return

        await self._handle_waiver(scope, receive, send)

    async def _handle_waiver(self, scope: Scope, receive: Receive, send: Send) -> None:
        token = _IN_WAIVER_REQUEST.set(True)
        try:
            await self.app(scope, receive, send)
        finally:
            _IN_WAIVER_REQUEST.reset(token)
