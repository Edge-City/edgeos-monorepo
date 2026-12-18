"""Exercise the FastAPI/Sentry stack without transmitting synthetic evidence."""

import logging
from uuid import uuid4

import pytest
import sentry_sdk
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from sentry_sdk.envelope import Envelope
from sentry_sdk.integrations.loguru import LoggingLevels, LoguruIntegration
from sentry_sdk.transport import Transport

from app.api.waiver.coverage import flag_evidence
from app.core.config import settings
from app.core.waiver_telemetry import (
    WaiverAccessLogFilter,
    WaiverServerErrorFilter,
    WaiverTelemetryMiddleware,
    drop_waiver_log,
    drop_waiver_transaction,
    sample_request_traces,
    scrub_waiver_event,
)


class MemoryTransport(Transport):
    def __init__(self):
        super().__init__()
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/v1/waivers"),
        ("POST", "/api/v1/waivers/my/sign"),
        ("GET", "/api/v1/check-ins/my/synthetic-popup/options"),
        ("POST", "/mount/api/v1/attendees/check-in/synthetic-ticket"),
    ],
)
def test_sentry_envelope_excludes_waiver_evidence(method, path, monkeypatch):
    # Only the request carries an upstream sampled trace; lifespan and client
    # instrumentation should not produce unrelated sampled transactions.
    monkeypatch.setattr(settings, "SENTRY_TRACES_SAMPLE_RATE", 0.0)
    # The in-process TestClient also logs its outbound URL; production clients
    # do not share the API's Sentry process.
    monkeypatch.setattr(logging.getLogger("httpx"), "disabled", True)
    transport = MemoryTransport()
    evidence_id = uuid4()
    with (
        sentry_sdk.isolation_scope() as scope,
        sentry_sdk.Client(
            dsn="https://synthetic@example.com/1",
            transport=transport,
            enable_logs=True,
            send_default_pii=False,
            max_request_body_size="never",
            traces_sampler=sample_request_traces,
            before_send=scrub_waiver_event,
            before_send_transaction=drop_waiver_transaction,
            before_send_log=drop_waiver_log,
            integrations=[
                LoguruIntegration(
                    sentry_logs_level=LoggingLevels.INFO.value,
                    level=LoggingLevels.INFO.value,
                    event_level=LoggingLevels.ERROR.value,
                ),
            ],
        ) as sentry_client,
    ):
        scope.set_client(sentry_client)
        app = FastAPI()
        app.add_middleware(WaiverTelemetryMiddleware)

        @app.api_route(path, methods=[method])
        def synthetic_sign(payload: dict[str, str], request: Request):
            local_guardian_contact = "synthetic-guardian@example.com"
            logging.getLogger("test.waiver").warning("%s", local_guardian_contact)
            flag_evidence("execution_unverifiable", evidence_id)
            sentry_sdk.add_breadcrumb(message=local_guardian_contact)
            sentry_sdk.get_isolation_scope().add_attachment(
                bytes=b"synthetic-waiver-attachment", filename="waiver.txt"
            )
            raise RuntimeError(
                f"{payload['typed_name']} {request.query_params['search']}"
            )

        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.request(
                method,
                path,
                params={"search": "synthetic-search@example.com"},
                json={"typed_name": "synthetic-waiver-name", "dob": "2008-11-12"},
                headers={
                    "Authorization": "Bearer synthetic-auth",
                    "sentry-trace": "12345678901234567890123456789012-1234567890123456-1",
                    "baggage": "sentry-transaction=synthetic-upstream,third-party=synthetic-baggage",
                },
            )
        assert response.status_code == 500
        sentry_client.flush()

    # The SDK also emits release-health session bookkeeping. Check all
    # envelopes for secrets and require one error with no other event items.
    (envelope,) = [
        envelope
        for envelope in transport.envelopes
        if any(item.type == "event" for item in envelope.items)
    ]
    assert all(
        item.type in {"event", "session", "sessions"}
        for envelope in transport.envelopes
        for item in envelope.items
    )
    (item,) = envelope.items
    assert item.type == "event"
    assert "trace" not in envelope.headers
    assert item.payload.json is not None
    assert item.payload.json["request"] == {"url": "/api/v1/waivers"}
    (exception,) = item.payload.json["exception"]["values"]
    assert exception["type"] == "RuntimeError"
    assert any(
        frame.get("function") == "synthetic_sign"
        for frame in exception["stacktrace"]["frames"]
    )
    assert all("vars" not in frame for frame in exception["stacktrace"]["frames"])
    serialized = b"".join(envelope.serialize() for envelope in transport.envelopes)
    for marker in (
        b"synthetic-search",
        b"synthetic-ticket",
        b"synthetic-waiver-name",
        b"2008-11-12",
        b"synthetic-guardian",
        b"synthetic-auth",
        b"synthetic-upstream",
        b"synthetic-baggage",
        b"synthetic-waiver-attachment",
        str(evidence_id).encode(),
    ):
        assert marker not in serialized


@pytest.mark.parametrize(
    ("path", "keep_query"),
    [
        ("/api/v1/waivers", False),
        ("/api/v1/waivers/my", False),
        ("/api/v1/w%61ivers/roster", False),
        ("/mount/api/v1/check-ins/my/synthetic-popup/options", False),
        ("/api/v1/check-ins/my/synthetic-popup", True),
        ("/api/v1/check-ins/my/synthetic-popup/options-extra", True),
        ("/api/v1/attendees/check-in/code/extra", True),
        ("/api/v1/waivers-summary", True),
    ],
)
def test_uvicorn_query_redaction_is_limited_to_waiver_routes(path, keep_query):
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "GET", f"{path}?search=synthetic@example.com", "1.1", 200),
        None,
    )
    assert WaiverAccessLogFilter().filter(record)
    assert ("synthetic@example.com" in record.getMessage()) is keep_query
    assert f"GET {path}" in record.getMessage()
    assert record.getMessage().endswith("200")


@pytest.mark.parametrize("suffix", ["", "/?search=synthetic"])
def test_uvicorn_redacts_scanner_ticket(suffix):
    path = f"/mount/api/v1/attendees/check-in/synthetic-ticket{suffix}"
    record = logging.LogRecord(
        "uvicorn.access",
        logging.INFO,
        __file__,
        1,
        '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "POST", path, "1.1", 200),
        None,
    )
    assert WaiverAccessLogFilter().filter(record)
    assert "synthetic" not in record.getMessage()
    assert "POST /api/v1/attendees/check-in/{code}" in record.getMessage()


@pytest.mark.parametrize(
    ("path", "keep_details"),
    [("/api/v1/waivers/my", False), ("/api/v1/waivers-summary", True)],
)
def test_uvicorn_duplicate_waiver_error_does_not_include_exception(path, keep_details):
    app = FastAPI()
    app.add_middleware(WaiverTelemetryMiddleware)

    @app.get(path)
    async def fail():
        raise RuntimeError("synthetic-error@example.com")

    with TestClient(app) as client, pytest.raises(RuntimeError) as exc_info:
        client.get(path)

    record = logging.LogRecord(
        "uvicorn.error",
        logging.ERROR,
        __file__,
        1,
        "Exception in ASGI application",
        (),
        (exc_info.type, exc_info.value, exc_info.value.__traceback__),
    )
    assert WaiverServerErrorFilter().filter(record)
    assert (record.exc_info is not None) is keep_details
    assert ("synthetic-error" in logging.Formatter().format(record)) is keep_details
