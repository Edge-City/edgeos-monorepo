"""The API compresses responses with GZipMiddleware.

Large, repetitive JSON/ICS payloads (e.g. a popup's ~310 KB public calendar
feed) dominated page-load time on slow connections. Compression itself is
Starlette's; this pins that the real application wires it in, nested inside
the request logging and waiver telemetry contexts.
"""

from starlette.middleware.gzip import GZipMiddleware


def test_real_app_wires_gzip_inside_request_context() -> None:
    from app.core.logging import RequestContextMiddleware
    from app.core.waiver_telemetry import WaiverTelemetryMiddleware
    from app.main import application

    classes = [m.cls for m in application.user_middleware]
    assert GZipMiddleware in classes, "GZipMiddleware not registered"
    # Waiver telemetry establishes redaction before the access logger runs.
    assert classes[:2] == [WaiverTelemetryMiddleware, RequestContextMiddleware]
    assert classes.index(GZipMiddleware) > classes.index(RequestContextMiddleware)
