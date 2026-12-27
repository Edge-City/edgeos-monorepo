"""Run with EDGEOS_WAIVER_BENCHMARK=1 pytest -s tests/api/test_waiver_coverage_benchmark.py."""

import cProfile
import gc
import os
import pstats
import sys
from base64 import b64encode
from collections import defaultdict
from datetime import UTC, date, datetime
from io import BytesIO
from random import Random
from time import perf_counter
from tracemalloc import get_traced_memory, start, stop
from uuid import UUID

import pytest
from PIL import Image
from sqlmodel import col, select

from app.api.attendee.models import Attendees
from app.api.waiver import crud
from app.api.waiver.coverage import Coverage, resign_boundary
from app.api.waiver.evidence import (
    canonical_sha256,
    normalize_signature,
    seal_execution,
    verify_execution,
)
from app.api.waiver.models import (
    WaiverSignature,
    WaiverSignatureParticipant,
    WaiverTemplateVersion,
)
from tests.api import test_waivers as waiver_fixtures
from tests.api.test_waivers import (
    BASE,
    _auth,
    _create_and_publish,
    _draft,
    _popup,
    _product,
    _publish,
    _roster,
    _ticket,
)

waiver_io = waiver_fixtures.waiver_io

_ATTENDEES = 3_000
_OLD_EXECUTIONS = 500


def _full_read_reference(db, tenant_id, popup_id, *, candidates=None):
    """Model the Round 5 full-read and verification path.

    Use the same candidate IDs, seals, and routes as the compact reader.
    Splitting the candidate query also avoids timing a pathological Postgres
    join plan instead of the cost of materializing and verifying full marks.
    """
    if candidates is None:
        candidates = select(Attendees.id).where(
            Attendees.tenant_id == tenant_id, Attendees.popup_id == popup_id
        )
    attendee_ids = db.exec(candidates).all()
    scope = (
        WaiverSignatureParticipant.tenant_id == tenant_id,
        WaiverSignatureParticipant.popup_id == popup_id,
    )
    signature_ids = db.exec(
        select(WaiverSignatureParticipant.signature_id)
        .where(
            *scope,
            col(WaiverSignatureParticipant.attendee_id).in_(attendee_ids),
        )
        .distinct()
    ).all()
    native = db.exec(
        select(WaiverSignature, WaiverTemplateVersion.version_number)
        .join(
            WaiverTemplateVersion,
            col(WaiverSignature.version_id) == col(WaiverTemplateVersion.id),
        )
        .where(
            WaiverSignature.tenant_id == tenant_id,
            WaiverSignature.popup_id == popup_id,
            col(WaiverSignature.id).in_(signature_ids),
        )
    ).all()
    signers = defaultdict(list)
    for participant in db.exec(
        select(WaiverSignatureParticipant).where(
            *scope,
            col(WaiverSignatureParticipant.signature_id).in_(
                [row.id for row, _ in native]
            ),
        )
    ):
        signers[participant.signature_id].append(participant)
    floor = resign_boundary(db, tenant_id, popup_id).version_number
    coverage = Coverage()
    for signature, version_number in native:
        participants = signers[signature.id]
        assert verify_execution(signature, participants)
        target = coverage.signed if version_number >= floor else coverage.outdated
        target.update(p.attendee_id for p in participants)
    return coverage


def _measure(label, operation):
    gc.collect()
    start()
    try:
        begun = perf_counter()
        operation()
        elapsed = perf_counter() - begun
        _, peak = get_traced_memory()
    finally:
        stop()
    sys.stdout.write(
        f"{label}: {elapsed:.3f}s, {peak / (1024 * 1024):.1f} MiB peak Python heap\n"
    )


@pytest.mark.skipif(
    os.getenv("EDGEOS_WAIVER_BENCHMARK") != "1", reason="opt-in synthetic benchmark"
)
@pytest.mark.usefixtures("waiver_io")
def test_waiver_coverage_cost(
    client, db, tenant_a, admin_token_tenant_a, viewer_token_tenant_a, monkeypatch
):
    popup = _popup(db, tenant_a)
    admin = _auth(admin_token_tenant_a)
    viewer = _auth(viewer_token_tenant_a)
    old = _create_and_publish(client, popup, admin)
    assert client.put(
        f"{BASE}/{popup.id}/template",
        headers=admin,
        json=_draft(title="Synthetic revision"),
    ).is_success
    current = _publish(client, popup, admin, requires_resign=True)
    versions = [
        db.get(WaiverTemplateVersion, UUID(value["id"])) for value in (old, current)
    ]
    attendees = [
        Attendees(
            tenant_id=popup.tenant_id, popup_id=popup.id, name=f"Synthetic {i:04}"
        )
        for i in range(_ATTENDEES)
    ]
    db.add_all(attendees)
    db.flush()
    # Exercise kiosk filtering on actual ticket holders with signed evidence.
    product = _product(db, popup)
    for attendee in attendees[:20]:
        _ticket(db, product, attendee)

    mark_file = BytesIO()
    Image.frombytes("L", (96, 96), Random(6).randbytes(96 * 96)).save(
        mark_file, format="PNG"
    )
    mark, digest = normalize_signature(
        "drawn", b64encode(mark_file.getvalue()).decode("ascii")
    )
    sys.stdout.write(
        f"{_ATTENDEES} attendees, {_ATTENDEES + _OLD_EXECUTIONS} executions, {len(mark)} bytes/mark\n"
    )
    for version, selection in zip(
        versions, (attendees[:_OLD_EXECUTIONS], attendees), strict=True
    ):
        signatures = []
        participants = []
        for attendee in selection:
            signed_at = datetime.now(UTC)
            signature = WaiverSignature(
                tenant_id=popup.tenant_id,
                popup_id=popup.id,
                version_id=version.id,
                content_sha256=version.content_sha256,
                source="kiosk",
                signer_user_id=version.published_by,
                signer_legal_name=attendee.name,
                esign_consent_at=signed_at,
                acknowledgments={"activities": True},
                signature_kind="drawn",
                signature_data=mark,
                signature_sha256=digest,
                submission_sha256=canonical_sha256([str(version.id), str(attendee.id)]),
                created_at=signed_at,
                record_digest="",
                record_hmac="",
                hmac_key_id="",
            )
            participant = WaiverSignatureParticipant(
                tenant_id=popup.tenant_id,
                popup_id=popup.id,
                signature_id=signature.id,
                attendee_id=attendee.id,
                role="self",
                legal_name=attendee.name,
                date_of_birth=date(1989, 2, 3),
                age_at_signing=37,
            )
            seal_execution(signature, [participant])
            signatures.append(signature)
            participants.append(participant)
        db.add_all(signatures)
        db.flush()
        db.add_all(participants)
    db.commit()

    def roster_page():
        data = _roster(client, popup, viewer, status="signed", limit=50)
        assert data["total"] == _ATTENDEES and len(data["results"]) == 50

    def roster_count():
        data = _roster(
            client, popup, viewer, status="signed", limit=1, offset=_ATTENDEES
        )
        assert data == {"total": _ATTENDEES, "results": []}

    def full_csv():
        count = 0
        for offset in range(0, _ATTENDEES, 200):
            response = client.post(
                f"{BASE}/{popup.id}/roster.csv",
                headers=viewer,
                json={"status": "signed", "limit": 200, "offset": offset},
            )
            assert (
                response.is_success
                and int(response.headers["X-Total-Count"]) == _ATTENDEES
            )
            count += response.content.count(b"\n") - 1
        assert count == _ATTENDEES

    def kiosk_search():
        assert not crud.search_kiosk_attendees(db, popup, search="Synthetic", limit=20)

    attendee_id = attendees[0].id

    def single_scan():
        status = crud.scan_status(db, popup.tenant_id, popup.id, attendee_id)
        assert status is not None and status.status == "signed" and status.required

    begun = perf_counter()
    roster_page()  # warm the app, database and tenant connection
    sys.stdout.write(f"cold page: {perf_counter() - begun:.3f}s\n")
    if os.getenv("EDGEOS_WAIVER_FULL_MARK_REFERENCE"):
        with monkeypatch.context() as patch:
            patch.setattr(crud, "resolve_coverage", _full_read_reference)
            for name, function in (
                ("page", roster_page),
                ("count", roster_count),
                ("full CSV", full_csv),
            ):
                _measure(f"full marks {name}", function)

    # Profile inside the synchronous resolver, not the HTTP test client's thread.
    if os.getenv("EDGEOS_WAIVER_PROFILE"):
        profiler = cProfile.Profile()
        resolver = crud.resolve_coverage
        with monkeypatch.context() as patch:
            patch.setattr(
                crud,
                "resolve_coverage",
                lambda *a, **kw: profiler.runcall(resolver, *a, **kw),
            )
            roster_page()
        pstats.Stats(profiler).strip_dirs().sort_stats("cumulative").print_stats(40)

    for _ in range(int(os.getenv("EDGEOS_WAIVER_REPEATS", "1"))):
        for name, function in (
            ("page", roster_page),
            ("count", roster_count),
            ("full CSV", full_csv),
            ("kiosk search", kiosk_search),
            ("single scan", single_scan),
        ):
            _measure(name, function)

    if os.getenv("EDGEOS_WAIVER_PROFILE"):
        for operation in (kiosk_search, single_scan):
            profiler = cProfile.Profile()
            profiler.runcall(operation)
            pstats.Stats(profiler).strip_dirs().sort_stats("cumulative").print_stats(15)
