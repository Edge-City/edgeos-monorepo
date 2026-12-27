import asyncio
import json
import stat
import sys
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from struct import pack_into
from uuid import UUID, uuid4
from zipfile import ZipFile, ZipInfo

import httpx
import pytest
from fastapi import HTTPException
from pydantic import SecretStr
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import text, update
from sqlalchemy.exc import ProgrammingError
from sqlmodel import select

from app.api.waiver import import_smartwaiver, smartwaiver
from app.api.waiver.models import WaiverAuditEvent, WaiverLegacyRecord
from app.core.config import settings
from tests.api import test_waivers as waiver_fixtures
from tests.api.test_waivers import (
    BASE,
    HMAC_SECRET,
    PrivateBucket,
    _attendee,
    _auth,
    _create_and_publish,
    _draft,
    _human_auth,
    _kiosk_session,
    _my_waiver,
    _participant,
    _popup,
    _publish,
    _roster,
    _sign,
    _signatures,
    _signing_body,
    _tenant_crud,
)

signer = waiver_fixtures.signer

VENDOR_CSV = (
    Path(__file__).parent / "fixtures/smartwaiver_participants.csv"
).read_bytes()
ALIAS_CSV = b"""Participant First Name,first_name_unused,last_name,Birthday,Created On,UUID,Email Address,Guardian,Photo_Consent,Waiver Title
Jamie,,Example,1990-06-15,2025-05-01T16:05:41-04:00,synthetic-family,jamie@example.com,,TRUE,Synthetic Waiver
Bad,,Date,02/30/1990,2025-05-01T20:05:41Z,synthetic-bad-date,bad@example.com,,,
Bad,,Email,1990-06-15,2025-05-01T20:05:41Z,synthetic-bad-email,no-address,,,
Bad,,Short
Bad,,ID,1990-06-15,2025-05-01T20:05:41Z,,bad@example.com,,,
"""


@pytest.fixture
def archive_bucket(monkeypatch):
    bucket = PrivateBucket()
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "test-key")
    monkeypatch.setattr(
        settings, "WAIVER_HMAC_KEYS", {"test-key": SecretStr(HMAC_SECRET)}
    )
    monkeypatch.setattr("app.api.waiver.legacy.get_waiver_storage", lambda: bucket)
    return bucket


def _pdf(label="Synthetic archived document"):
    output = BytesIO()
    document = Canvas(output, invariant=True)
    document.drawString(50, 50, label)
    document.save()
    return output.getvalue()


def _zip(*members):
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, data in members:
            archive.writestr(name, data)
    return output.getvalue()


def _import(client, url, auth, csv=VENDOR_CSV, files=()):
    return client.post(
        f"{url}/import",
        headers=auth,
        files=[("participant_csv", ("participants.csv", csv, "text/csv")), *files],
    )


def _list(client, url, auth, **params):
    response = client.get(url, headers=auth, params=params)
    assert response.is_success, response.text
    return response.json()


def test_slow_import_does_not_block_ordinary_traffic(
    client, db, tenant_a, admin_token_tenant_a, monkeypatch
):
    popup = _popup(db, tenant_a)
    base = f"{BASE}/{popup.id}"
    url = f"{base}/legacy/import"
    headers = _auth(admin_token_tenant_a)

    async def run():
        started, release = asyncio.Event(), asyncio.Event()

        async def upload():
            started.set()
            await release.wait()
            yield b"--test--\r\n"

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=client.app),
            base_url="http://testserver",
            headers=headers,
        ) as api:
            def submit():
                return api.post(
                    url,
                    headers={"Content-Type": "multipart/form-data; boundary=test"},
                    content=upload(),
                )

            first = asyncio.create_task(submit())
            try:
                await asyncio.wait_for(started.wait(), timeout=5)
                ordinary = await asyncio.wait_for(api.get(f"{base}/config"), timeout=5)
                assert ordinary.status_code == 200
                busy = await asyncio.wait_for(api.post(url), timeout=5)
                assert busy.status_code == 429
            finally:
                release.set()
                await first
            release.clear()
            monkeypatch.setattr("app.api.waiver.router._IMPORT_UPLOAD_SECONDS", 0.05)
            assert (await asyncio.wait_for(submit(), timeout=5)).status_code == 408
            assert (await api.post(url)).status_code == 415

    asyncio.run(run())


def _approval_body(record):
    return {
        "expected_attendee_id": record["matched_attendee_id"],
        "expected_approval_revision": record["approval_revision"],
        "expected_archive_sha256": record["original_pdf_sha256"],
        "expected_cutoff_version_id": record["current_cutoff_version_id"],
    }


def _reject_body(record):
    return {
        "expected_attendee_id": record["matched_attendee_id"],
        "expected_approval_revision": record["approval_revision"],
    }


def _match_body(record, attendee_id):
    return _reject_body(record) | {"attendee_id": str(attendee_id)}


def _assert_review_changed(response):
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "review_changed"


def _assert_evidence_unverifiable(response):
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "evidence_unverifiable"


EXPORT = (
    b"First,Last,DOB Year,DOB Month,DOB Day,Waiver Date,Waiver ID,Status,"
    b"I certify that I am 18 years of age or older,"
    b"I certify that I am 18 years of age or older,"
    b'"I hereby consent to being photographed and recorded by Spring Club during my '
    b"participation. I understand that these images and recordings may be used for promotional "
    b"and marketing purposes, and I waive any rights to compensation and ownership of these "
    b'images and recordings."\n'
    b"Import,Test,1992,2,29,2025/03/04 01:00:00,id_1-A,Pending Email Verification,Yes,,No\n"
    b"Second,Test,1991,2,28,2025/03/04 01:00:00,id_2,Completed Online,,Yes,Yes\n"
)


def test_split_export_preview_interrupt_retry_and_approval(
    client, db, tenant_a, archive_bucket, admin_token_tenant_a, monkeypatch
):
    popup = _popup(db, tenant_a)
    attendee = _attendee(db, popup, name="Import Test", email="test@example.com")
    db.commit()
    url = f"{BASE}/{popup.id}/legacy"
    admin = _auth(admin_token_tenant_a)
    first = ("2025_03_04_Éva Ann_De_la_Cruz_id_1-A.pdf", _pdf("One"))
    second = ("2025_03_04_Test_id_2.pdf", _pdf("Two"))

    def send(*members, dry=False):
        return client.post(
            f"{url}/import",
            headers=admin,
            params={"dry_run": dry},
            files={
                "participant_csv": ("participants.csv", EXPORT),
                "pdf_zip": ("originals.zip", _zip(*members)),
            },
        )

    preview = send(first, second, ("other.pdf", b"not parsed"), dry=True).json()
    assert preview["imported"] == preview["pdfs_linked"] == 2
    assert preview["pending_verification"] == preview["pdfs_not_in_csv"] == 1
    assert not preview["pdf_issues"] and not archive_bucket.uploads
    assert not db.exec(
        select(WaiverLegacyRecord).where(WaiverLegacyRecord.popup_id == popup.id)
    ).all()
    assert not db.exec(
        select(WaiverAuditEvent).where(WaiverAuditEvent.popup_id == popup.id)
    ).all()

    upload = archive_bucket.upload_bytes

    def interrupted(*args):
        if archive_bucket.uploads:
            raise OSError
        upload(*args)

    with monkeypatch.context() as patch:
        patch.setattr(archive_bucket, "upload_bytes", interrupted)
        assert send(first, second).status_code == 503
    assert len(archive_bucket.objects) == 1
    assert _list(client, url, admin)["total"] == 0
    assert send(first).json()["pdfs_missing"] == 1
    pending = _list(client, url, admin, pending_only=True)
    assert pending["total"] == 1
    record = pending["results"][0]
    participant = record["participant"]
    assert participant["photo_consent"] is False
    assert participant["source_status"] == "Pending Email Verification"
    assert participant["unzoned_waiver_date"] == "2025/03/04 01:00:00"
    assert participant["signed_at"] == "2025-03-04T01:00:00"
    target = f"{url}/{record['id']}"
    matched = client.post(
        f"{target}/match", headers=admin, json=_match_body(record, attendee.id)
    )
    assert matched.is_success
    approved = client.post(
        f"{target}/coverage", headers=admin, json=_approval_body(matched.json())
    )
    assert approved.is_success
    assert send(second, dry=True).json()["pdfs_linked"] == 1
    assert _list(client, url, admin, has_pdf=False)["total"] == 1
    result = send(second).json()
    assert result["duplicates"] == 2 and not result["imported"]
    assert result["pdfs_linked"] == 1 and result["pdfs_missing"] == 0
    assert _list(client, url, admin, pending_only=True)["results"] == [approved.json()]
    assert _list(client, url, admin, has_pdf=True)["total"] == 2


@pytest.mark.usefixtures("archive_bucket")
@pytest.mark.parametrize("birth", [b"2007,3,4", b"2015,3,4"])
def test_possible_or_known_minor_cannot_clear_without_guardian(
    client, db, tenant_a, admin_token_tenant_a, birth
):
    popup = _popup(db, tenant_a)
    attendee = _attendee(db, popup, name="Import Test", email="test@example.com")
    db.commit()
    url = f"{BASE}/{popup.id}/legacy"
    admin = _auth(admin_token_tenant_a)
    result = _import(
        client,
        url,
        admin,
        EXPORT.replace(b"1992,2,29", birth),
        [("pdfs", ("id_1-A.pdf", _pdf()))],
    )
    assert result.json()["pdfs_linked"] == 1
    record = _list(client, url, admin, pending_only=True)["results"][0]
    target = f"{url}/{record['id']}"
    match = client.post(
        f"{target}/match", headers=admin, json=_match_body(record, attendee.id)
    )
    approval = client.post(
        f"{target}/coverage", headers=admin, json=_approval_body(match.json())
    )
    assert approval.status_code == 409
    assert approval.json()["detail"]["code"] == "guardian_required"
    assert _roster(client, popup, admin, status="legacy")["total"] == 0


def test_export_dates_consent_and_duplicate_headers():
    def parse(data):
        return smartwaiver.read_csv(BytesIO(data)).rows[0]

    assert (
        parse(EXPORT.replace(b"1992,2,29", b"1991,2,29")).issue
        == "invalid_date_of_birth"
    )
    assert (
        parse(EXPORT.replace(b"1992,2,29", b"1992,,29")).issue
        == "invalid_date_of_birth"
    )
    both = EXPORT.replace(b"DOB Year", b"DOB,DOB Year").replace(
        b"1992,", b"02/28/1992,1992,"
    )
    assert parse(both).issue == "invalid_date_of_birth"
    assert parse(both.replace(b"02/28", b"02/29")).participant.date_of_birth.day == 29
    assert parse(EXPORT.replace(b",No\n", b",Maybe\n")).issue == "invalid_photo_consent"
    for org in (b"Spring Club", b"Club Inc or Group LLC", b"Group LLC and Club Inc"):
        participant = parse(EXPORT.replace(b"Spring Club", org)).participant
        assert participant.photo_consent is False
    paired = (
        EXPORT.replace(
            b'"I hereby',
            b'Guardian Photo Consent,"Consent to Photographing and Recording: I hereby',
        )
        .replace(
            b'recordings."',
            b'recordings. * If you click no, you will be given a lanyard at check-in. *"',
        )
        .replace(b",No\n", b",Yes,No\n")
        .replace(b",,Yes,Yes\n", b",,Yes,No,Yes\n")
    )
    parsed = smartwaiver.read_csv(BytesIO(paired))
    assert [row.participant.photo_consent for row in parsed.rows] == [False, True]
    assert "Guardian Photo Consent" in parsed.photo_consent_warning
    for wording in (b"Guardian: I hereby", b"I do not"):
        changed = EXPORT.replace(b"I hereby", wording)
        assert parse(changed).participant.photo_consent is None
        assert "not read" in smartwaiver.read_csv(BytesIO(changed)).photo_consent_warning
    with pytest.raises(HTTPException, match="Multiple photo consent"):
        parse(b"Photo Consent," + EXPORT)
    for duplicate in (b"First", smartwaiver.CERTIFICATION.encode()):
        with pytest.raises(HTTPException, match="duplicate headers"):
            parse(duplicate + b"," + EXPORT)
    person = parse(EXPORT).participant
    earliest, latest = smartwaiver.signing_bounds(
        person.signed_at, person.unzoned_waiver_date
    )
    assert earliest == datetime(2025, 3, 3, 11, tzinfo=UTC)
    assert latest == datetime(2025, 3, 4, 13, tzinfo=UTC)
    assert (
        parse(EXPORT.replace(b"1992,2,29", b"2025,3,4")).issue
        == "invalid_date_of_birth"
    )
    now = datetime.now(UTC).strftime("%Y/%m/%d %H:%M:%S").encode()
    assert (
        parse(EXPORT.replace(b"2025/03/04 01:00:00", now)).issue == "invalid_signed_at"
    )


@pytest.mark.parametrize("fault", ["os._exit(1)", "signal.pause()"])
def test_checker_failure_only_skips_affected_original(
    fault, client, db, tenant_a, archive_bucket, admin_token_tenant_a, monkeypatch
):
    # Inject a worker death or hang on one input, leaving real parsing and
    # subprocess supervision in place for both adjacent valid files.
    faulty = smartwaiver._PDF_CHECK.replace(
        "    pid = os.fork()",
        f"    if b'fault-marker' in data: {fault}\n    pid = os.fork()",
    )
    monkeypatch.setattr(smartwaiver, "_PDF_CHECK", faulty)
    monkeypatch.setattr(smartwaiver, "_PDF_TIMEOUT", 1.0)
    popup = _popup(db, tenant_a)
    url = f"{BASE}/{popup.id}/legacy"
    third = EXPORT.splitlines()[-1].replace(b"id_2", b"id_3")
    first, last = _pdf("First"), _pdf("Last")
    result = _import(
        client,
        url,
        _auth(admin_token_tenant_a),
        EXPORT + third + b"\n",
        files=[
            ("pdfs", ("id_1-A.pdf", first)),
            ("pdfs", ("id_2.pdf", b"%PDF-1.7\nfault-marker\n%%EOF")),
            ("pdfs", ("id_3.pdf", last)),
        ],
    )
    assert result.is_success
    assert result.json()["pdf_issues"] == [{"file": 2, "issue": "invalid_pdf"}]
    assert result.json()["pdfs_linked"] == 2
    assert set(archive_bucket.objects.values()) == {first, last}


def test_unavailable_pdf_parser_is_not_reported_as_bad_evidence(monkeypatch):
    monkeypatch.setattr(smartwaiver, "_PDF_CHECK", "raise SystemExit(2)")
    with pytest.raises(HTTPException) as error:
        list(smartwaiver.read_pdfs([("one.pdf", BytesIO(_pdf()))], None, {"one"}))
    assert error.value.status_code == 503


def test_photo_warning_reports_only_unknown_header_and_not_answers(
    client, db, tenant_a, admin_token_tenant_a
):
    popup = _popup(db, tenant_a)
    url = f"{BASE}/{popup.id}/legacy/import?dry_run=true"

    def preview(header):
        data = ALIAS_CSV.replace(b"Photo_Consent", header).replace(
            b"TRUE", b"private-answer"
        )
        return client.post(
            url,
            headers=_auth(admin_token_tenant_a),
            files={"participant_csv": ("export.csv", data)},
        ).json()

    absent = preview(b"Other question")
    assert absent["photo_consent_warning"] == "No photo consent column was recognized."
    unexpected = preview(b"May we photograph attendees? " + b"x" * 500)
    warning = unexpected["photo_consent_warning"]
    assert "not read" in warning and "May we photograph attendees?" in warning
    assert len(warning) < 400 and "private-answer" not in json.dumps(unexpected)
    assert unexpected["imported"] == 1


def test_ambiguous_exact_or_suffix_pdf_never_links():
    entries = [
        (name, BytesIO(_pdf()))
        for name in (
            "id_1-A.pdf",
            "2025_03_04_Jane_id_1-A.pdf",
            "1-A.pdf",
            "Jane_1-A.pdf",
        )
    ]
    issues = smartwaiver.read_pdfs(entries, None, {"id_1-A", "1-A"})
    assert [item.issue for item in issues] == [
        "ambiguous_pdf",
        "ambiguous_pdf",
        "duplicate_pdf",
        "duplicate_pdf",
    ]


def test_family_reimport_pdf_backfill_hash_and_audited_download(
    client,
    db,
    tenant_a,
    archive_bucket,
    admin_token_tenant_a,
    operator_token_tenant_a,
):
    popup = _popup(db, tenant_a, enabled=False)
    url = f"{BASE}/{popup.id}/legacy"
    admin = _auth(admin_token_tenant_a)
    operator = _auth(operator_token_tenant_a)
    first = _import(client, url, admin)
    assert first.is_success, first.text
    assert first.json()["imported"] == 2
    before = _list(
        client, url, admin, has_pdf=False, source_waiver_id="synthetic-family"
    )
    assert before["total"] == 2
    assert not _signatures(db, popup)

    pdf = _pdf()
    digest = sha256(pdf).hexdigest()
    key = f"{tenant_a.id}/waivers/{popup.id}/legacy/{digest}.pdf"
    files = [("pdf_zip", ("originals.zip", _zip(("export/synthetic-family.PDF", pdf))))]
    for linked in (2, 0):
        result = _import(client, url, admin, files=files)
        assert result.is_success, result.text
        assert result.json() == {
            "imported": 0,
            "duplicates": 2,
            "invalid": 0,
            "pdfs_linked": linked,
            "total": 2,
            "dry_run": False,
            "pending_verification": 0,
            "pdfs_missing": 0,
            "pdfs_not_in_csv": 0,
            "photo_consent_warning": None,
            "rows": [
                {"row": 2, "outcome": "duplicate", "issue": None},
                {"row": 3, "outcome": "duplicate", "issue": None},
            ],
            "pdf_issues": [],
        }
    assert archive_bucket.uploads == 1
    assert archive_bucket.objects == {key: pdf}
    records = _list(client, url, admin, has_pdf=True)["results"]
    assert {row["id"] for row in records} == {row["id"] for row in before["results"]}
    assert {row["original_pdf_sha256"] for row in records} == {digest}
    assert {row["current_cutoff_version_id"] for row in records} == {None}
    family = {row["participant"]["first_name"]: row["participant"] for row in records}
    child = family["Taylor"]
    assert child == {
        "first_name": "Taylor",
        "middle_name": "Lee",
        "last_name": "Example",
        "date_of_birth": "2021-06-15",
        "signed_at": "2025-05-01T20:05:41Z",
        "photo_consent": False,
        "guardian_name": "Jamie Ray Example",
        "email": "jamie@example.com",
        "template_name": "Synthetic Waiver",
        "event_name": "Synthetic Gathering",
        "source_status": "Completed Online",
    }
    assert family["Jamie"]["photo_consent"] is True
    pdf_url = f"{url}/{records[0]['id']}/pdf"
    response = client.get(pdf_url, headers=operator)
    assert response.is_success, response.text
    assert response.content == pdf
    assert response.headers["content-disposition"].startswith("attachment;")
    assert response.headers["cache-control"] == "private, no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-type"] == "application/octet-stream"
    archive_bucket.objects[key] = _pdf("Changed")
    assert client.get(pdf_url, headers=operator).status_code == 503
    audits = db.exec(
        select(WaiverAuditEvent).where(WaiverAuditEvent.popup_id == popup.id)
    ).all()
    assert sorted(audit.event for audit in audits) == [
        "legacy_imported",
        "legacy_imported",
        "legacy_list",
        "legacy_list",
        "legacy_pdf_attached",
        "legacy_pdf_attached",
        "legacy_pdf_download",
    ]
    assert [
        audit.event_metadata for audit in audits if audit.event == "legacy_list"
    ] == [
        {"result_count": "2", "outcome": "success"},
        {"result_count": "2", "outcome": "success"},
    ]
    assert all(audit.actor_user_id for audit in audits)


def test_alias_headers_and_invalid_rows(client, db, tenant_a, admin_token_tenant_a):
    popup = _popup(db, tenant_a)
    admin = _auth(admin_token_tenant_a)
    url = f"{BASE}/{popup.id}/legacy"
    response = _import(client, url, admin, b"\xef\xbb\xbf" + ALIAS_CSV)
    assert response.is_success, response.text
    response = response.json()
    assert response["imported"] == 1
    assert response["invalid"] == 4
    assert [(row["row"], row["issue"]) for row in response["rows"]] == [
        (2, None),
        (3, "invalid_date_of_birth"),
        (4, "invalid_email"),
        (5, "wrong_column_count"),
        (6, "invalid_waiver_id"),
    ]
    result = _list(client, url, admin)["results"][0]
    assert result["participant"]["signed_at"] == "2025-05-01T20:05:41Z"
    assert result["participant"]["photo_consent"] is True
    assert result["status"] == "unmatched"
    assert _import(client, url, admin, b"First,Last\nJamie,Example").status_code == 422
    assert _import(client, url, admin, VENDOR_CSV + b'"unterminated').status_code == 422
    assert _list(client, url, admin)["total"] == 1


def test_proposals_never_clear_and_confirm_reject_manual_change_roster(
    client,
    db,
    tenant_a,
    archive_bucket,
    admin_token_tenant_a,
):
    popup = _popup(db, tenant_a)
    candidate = _attendee(
        db,
        popup,
        email="JAMIE@example.com",
        additional_data={"date_of_birth": "1990-06-15"},
    )
    same_name_dob = _attendee(
        db,
        popup,
        email="other@example.com",
        additional_data={"date_of_birth": "1990-06-15"},
    )
    _attendee(
        db,
        popup,
        email="jamie@example.com",
        additional_data={"date_of_birth": "1990-06-16"},
    )
    manual_target = _attendee(
        db, popup, name="Different Person", email="jamie@example.com"
    )
    other_popup = _popup(db, tenant_a)
    _attendee(db, other_popup, email="jamie@example.com")
    db.commit()
    admin = _auth(admin_token_tenant_a)
    url = f"{BASE}/{popup.id}/legacy"
    response = _import(client, url, admin)
    assert response.is_success, response.text
    response = _list(client, url, admin, status="proposed")
    assert response["total"] == 1
    record = response["results"][0]
    assert record["matched_attendee_id"] is None
    assert record["matched_at"] is None
    assert [(item["attendee_id"], item["score"]) for item in record["proposals"]] == [
        (str(candidate.id), 9),
        (str(same_name_dob.id), 7),
    ]
    assert _roster(client, popup, admin, status="legacy")["total"] == 0
    match_url = f"{url}/{record['id']}"
    confirm = client.post(
        f"{match_url}/confirm", headers=admin, json={"attendee_id": str(candidate.id)}
    )
    assert confirm.is_success, confirm.text
    assert confirm.json()["status"] == "legacy"
    assert confirm.json()["matched_attendee_name"] == candidate.name
    assert confirm.json()["coverage_verified_at"] is None
    assert _roster(client, popup, admin, status="legacy")["total"] == 0
    coverage_url = f"{match_url}/coverage"
    _assert_review_changed(
        client.post(
            coverage_url,
            headers=admin,
            json=_approval_body(confirm.json()) | {"expected_archive_sha256": "0" * 64},
        )
    )
    imported = _import(
        client, url, admin, files=[("pdfs", ("synthetic-family.pdf", _pdf()))]
    )
    assert imported.is_success, imported.text
    assert archive_bucket.uploads == 1
    assert _roster(client, popup, admin, status="legacy")["total"] == 0
    reviewed = _list(client, url, admin, attendee_id=candidate.id)["results"][0]
    approval = _approval_body(reviewed)
    assert client.post(coverage_url, headers=admin).status_code == 422
    for field in approval:
        missing = {key: value for key, value in approval.items() if key != field}
        assert client.post(coverage_url, headers=admin, json=missing).status_code == 422
    _assert_review_changed(
        client.post(
            coverage_url,
            headers=admin,
            json=approval | {"expected_archive_sha256": "0" * 64},
        )
    )
    _assert_review_changed(
        client.post(
            coverage_url,
            headers=admin,
            json=approval | {"expected_cutoff_version_id": str(uuid4())},
        )
    )
    verified = client.post(coverage_url, headers=admin, json=approval)
    assert verified.is_success, verified.text
    timestamp = verified.json()["coverage_verified_at"]
    assert timestamp
    assert (
        client.post(
            coverage_url, headers=admin, json=_approval_body(verified.json())
        ).json()["coverage_verified_at"]
        == timestamp
    )
    assert _roster(client, popup, admin, status="legacy")["total"] == 1
    matched = _list(client, url, admin, attendee_id=candidate.id)["results"][0]
    assert matched["matched_attendee_name"] == candidate.name
    assert matched["coverage_verified_at"] == timestamp
    manual = client.post(
        f"{match_url}/match",
        headers=admin,
        json=_match_body(matched, manual_target.id),
    )
    assert manual.is_success, manual.text
    assert manual.json()["matched_attendee_id"] == str(manual_target.id)
    assert manual.json()["matched_attendee_name"] == manual_target.name
    listed = _list(client, url, admin, attendee_id=manual_target.id)
    assert listed["results"][0]["matched_attendee_name"] == manual_target.name
    assert manual.json()["coverage_verified_at"] is None
    _assert_review_changed(client.post(coverage_url, headers=admin, json=approval))
    assert _roster(client, popup, admin, status="legacy")["total"] == 0
    new_approval = _approval_body(manual.json())
    approved = client.post(coverage_url, headers=admin, json=new_approval)
    assert approved.is_success, approved.text
    reject = client.post(
        f"{match_url}/reject", headers=admin, json=_reject_body(approved.json())
    )
    assert reject.is_success, reject.text
    assert reject.json()["status"] == "rejected"
    assert reject.json()["coverage_verified_at"] is None
    _assert_review_changed(client.post(coverage_url, headers=admin, json=new_approval))
    assert _roster(client, popup, admin, status="legacy")["total"] == 0
    assert _import(client, url, admin).json()["duplicates"] == 2
    assert _list(client, url, admin, status="rejected")["total"] == 1
    assert (
        client.post(
            f"{match_url}/confirm",
            headers=admin,
            json={"attendee_id": str(candidate.id)},
        ).status_code
        == 409
    )
    assert _roster(client, popup, admin, status="legacy")["total"] == 0
    assert not _signatures(db, popup)
    events = db.exec(
        select(WaiverAuditEvent).where(
            WaiverAuditEvent.popup_id == popup.id,
            WaiverAuditEvent.event == "legacy_coverage_verified",
        )
    ).all()
    assert {event.event_metadata["attendee_id"] for event in events} == {
        str(candidate.id),
        str(manual_target.id),
    }
    assert len(events) == 2


@pytest.mark.usefixtures("archive_bucket")
def test_stale_review_cannot_remove_a_new_approval_for_the_same_attendee(
    client, db, tenant_a, admin_token_tenant_a, monkeypatch
):
    popup = _popup(db, tenant_a)
    attendee = _attendee(db, popup)
    other = _attendee(db, popup, "Other Synthetic Attendee")
    db.commit()
    admin = _auth(admin_token_tenant_a)
    url = f"{BASE}/{popup.id}/legacy"
    imported = _import(
        client, url, admin, files=[("pdfs", ("synthetic-family.pdf", _pdf()))]
    )
    assert imported.is_success, imported.text
    record = _list(client, url, admin)["results"][0]
    record_url = f"{url}/{record['id']}"
    reject_url = f"{record_url}/reject"

    def approve(reviewed):
        matched = client.post(
            f"{record_url}/match",
            headers=admin,
            json=_match_body(reviewed, attendee.id),
        )
        assert matched.is_success, matched.text
        response = client.post(
            f"{record_url}/coverage", headers=admin, json=_approval_body(matched.json())
        )
        assert response.is_success, response.text
        assert (
            response.json()["approval_revision"] != matched.json()["approval_revision"]
        )
        return response.json()

    first = approve(record)
    stale = _reject_body(first)
    assert client.post(reject_url, headers=admin).status_code == 422
    for field in stale:
        missing = {key: value for key, value in stale.items() if key != field}
        assert client.post(reject_url, headers=admin, json=missing).status_code == 422
    _assert_review_changed(
        client.post(
            reject_url, headers=admin, json=stale | {"expected_attendee_id": None}
        )
    )
    rejected = client.post(reject_url, headers=admin, json=stale)
    assert rejected.is_success, rejected.text
    assert rejected.json()["approval_revision"] != first["approval_revision"]

    current = approve(rejected.json())
    assert current["matched_attendee_id"] == first["matched_attendee_id"]
    assert current["approval_revision"] != first["approval_revision"]
    _assert_review_changed(
        client.post(f"{record_url}/coverage", headers=admin, json=_approval_body(first))
    )
    assert _roster(client, popup, admin, status="legacy")["total"] == 1
    match_url = f"{record_url}/match"
    stale_match = _match_body(first, other.id)
    fresh_match = _match_body(current, other.id)
    for field in fresh_match:
        missing = {key: value for key, value in fresh_match.items() if key != field}
        assert client.post(match_url, headers=admin, json=missing).status_code == 422
    for body in (stale_match, fresh_match | {"expected_attendee_id": None}):
        _assert_review_changed(client.post(match_url, headers=admin, json=body))
    reason = "Synthetic exceptional review."
    with monkeypatch.context() as missing_key:
        missing_key.setattr(settings, "WAIVER_HMAC_KEYS", {})
        for body in (stale, stale | {"reason": reason}):
            _assert_review_changed(client.post(reject_url, headers=admin, json=body))
        _assert_evidence_unverifiable(
            client.post(reject_url, headers=admin, json=_reject_body(current))
        )
    assert _roster(client, popup, admin, status="legacy")["total"] == 1
    (unchanged,) = _list(client, url, admin, attendee_id=attendee.id)["results"]
    assert _reject_body(unchanged) == _reject_body(current)


@pytest.mark.usefixtures("archive_bucket")
@pytest.mark.parametrize(
    "malformed",
    [
        {"source_data": []},
        {"proposals": {"attendee_id": "not-a-proposal-list"}},
        {
            "proposals": [
                {
                    "attendee_id": "not-a-uuid",
                    "score": 6,
                    "matched_on": ["name", "email"],
                }
            ]
        },
        {"source_overrides": {"photo_consent": "__OVERSIZED_INTEGER__"}},
        {
            "proposals": [
                {
                    "attendee_id": "12345678-1234-1234-1234-123456789abc",
                    "score": "__OVERSIZED_INTEGER__",
                    "matched_on": ["name", "email"],
                }
            ]
        },
    ],
    ids=[
        "source-not-object",
        "proposals-not-array",
        "invalid-proposal",
        "oversized-source-integer",
        "oversized-proposal-score",
    ],
)
def test_malformed_legacy_review_is_quarantined_per_record(
    client, db, tenant_a, admin_token_tenant_a, malformed
):
    popup = _popup(db, tenant_a)
    attendee = _attendee(db, popup)
    db.commit()
    admin = _auth(admin_token_tenant_a)
    url = f"{BASE}/{popup.id}/legacy"
    vendor_row = next(
        row
        for row in smartwaiver.read_csv(BytesIO(VENDOR_CSV)).rows
        if isinstance(row, smartwaiver.ImportRow)
    )
    record_id = uuid4()
    source_data = vendor_row.participant.model_dump(mode="json") | malformed.get(
        "source_overrides", {}
    )

    def raw_json(value):
        # Bind JSON text so the oversized integer is decoded only by Postgres.
        return json.dumps(value).replace('"__OVERSIZED_INTEGER__"', "9" * 5000)

    db.execute(
        text("""
            INSERT INTO waiver_legacy_records (
                id, tenant_id, popup_id, source_waiver_id, participant_key,
                source_data, proposals
            ) VALUES (
                :id, :tenant_id, :popup_id, :source_waiver_id, :participant_key,
                CAST(:source_data AS jsonb), CAST(:proposals AS jsonb)
            )
        """),
        {
            "id": record_id,
            "tenant_id": tenant_a.id,
            "popup_id": popup.id,
            "source_waiver_id": vendor_row.source_id,
            "participant_key": vendor_row.participant.participant_key,
            "source_data": raw_json(malformed.get("source_data", source_data)),
            "proposals": raw_json(malformed.get("proposals", [])),
        },
    )
    db.commit()
    record_url = f"{url}/{record_id}"
    imported = _import(
        client, url, admin, files=[("pdfs", ("synthetic-family.pdf", _pdf()))]
    )
    assert imported.is_success, imported.text
    assert imported.json()["invalid"] == 1
    assert imported.json()["imported"] == 1
    assert imported.json()["pdfs_linked"] == 1
    listed = _list(client, url, admin)
    assert listed["total"] == 2
    by_id = {row["id"]: row for row in listed["results"]}
    bad = by_id.pop(str(record_id))
    assert bad["participant"] is None
    assert bad["proposals"] == []
    assert bad["original_pdf_sha256"] is None
    assert bad["coverage_verified_at"] is None
    assert bad["matched_attendee_id"] is None
    (sibling,) = by_id.values()
    assert sibling["participant"] is not None
    assert sibling["original_pdf_sha256"] is not None

    for action in ("match", "confirm"):
        _assert_evidence_unverifiable(
            client.post(
                f"{record_url}/{action}",
                headers=admin,
                json=_match_body(bad, attendee.id)
                if action == "match"
                else {"attendee_id": str(attendee.id)},
            )
        )
    rejected = client.post(
        f"{record_url}/reject", headers=admin, json=_reject_body(bad)
    )
    assert rejected.is_success, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["matched_attendee_id"] is None
    assert rejected.json()["participant"] is None


def test_publication_invalidates_legacy_coverage(
    client, db, tenant_a, admin_token_tenant_a, archive_bucket
):
    popup = _popup(db, tenant_a)
    attendee = _attendee(db, popup)
    db.commit()
    url = f"{BASE}/{popup.id}/legacy"
    admin = _auth(admin_token_tenant_a)
    _create_and_publish(client, popup, admin)
    imported = _import(
        client, url, admin, files=[("pdfs", ("synthetic-family.pdf", _pdf()))]
    )
    assert imported.is_success, imported.text
    assert archive_bucket.uploads == 1
    record = _list(client, url, admin)["results"][0]
    record_url = f"{url}/{record['id']}"
    coverage_url = f"{record_url}/coverage"
    _assert_review_changed(
        client.post(
            coverage_url,
            headers=admin,
            json=_approval_body(record) | {"expected_attendee_id": str(attendee.id)},
        )
    )
    match = client.post(
        f"{record_url}/match", headers=admin, json=_match_body(record, attendee.id)
    )
    assert match.is_success, match.text
    approval = _approval_body(match.json())
    verified = client.post(coverage_url, headers=admin, json=approval)
    assert verified.is_success, verified.text
    assert _roster(client, popup, admin, status="legacy")["total"] == 1
    changed = client.put(
        f"{BASE}/{popup.id}/template",
        headers=admin,
        json=_draft() | {"settings": {"majority_age": 19}},
    )
    assert changed.status_code == 200, changed.text
    cutoff = _publish(client, popup, admin, requires_resign=True)
    assert _roster(client, popup, admin, status="legacy")["total"] == 0
    assert _roster(client, popup, admin, status="outdated")["total"] == 1
    _assert_review_changed(client.post(coverage_url, headers=admin, json=approval))
    current = _list(client, url, admin, attendee_id=attendee.id)["results"][0]
    assert current["current_cutoff_version_id"] == cutoff["id"]
    assert current["coverage_verified_at"] is None
    response = client.post(coverage_url, headers=admin, json=_approval_body(current))
    _assert_review_changed(response)
    assert "predates" in response.text


@pytest.mark.usefixtures("archive_bucket")
def test_mixed_legacy_keys_and_channel_consistency(
    client, db, signer, admin_token_tenant_a, monkeypatch
):
    popup, human, attendee, _ = signer
    portal = _human_auth(human)
    admin = _auth(admin_token_tenant_a)
    path = f"{BASE}/{popup.id}"
    url = f"{path}/legacy"
    archive_keys = settings.WAIVER_HMAC_KEYS
    all_keys = archive_keys | {
        "publication-key": SecretStr(f"publication-{HMAC_SECRET}"),
        "approval-key": SecretStr(f"approval-{HMAC_SECRET}"),
    }
    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", all_keys)
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "publication-key")
    draft = client.post(f"{path}/template", headers=admin, json=_draft())
    assert draft.is_success, draft.text
    cutoff = _publish(client, popup, admin, requires_resign=True)
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "test-key")

    csv = ALIAS_CSV.replace(
        b"2025-05-01T16:05:41-04:00", cutoff["published_at"].encode()
    )
    imported = _import(
        client, url, admin, csv=csv, files=[("pdfs", ("synthetic-family.pdf", _pdf()))]
    )
    assert imported.is_success, imported.text
    assert imported.json()["pdfs_linked"] == 1
    (record,) = _list(client, url, admin)["results"]
    record_url = f"{url}/{record['id']}"
    match = client.post(
        f"{record_url}/match", headers=admin, json=_match_body(record, attendee.id)
    )
    assert match.is_success, match.text
    assert match.json()["current_cutoff_version_id"] == cutoff["id"]
    coverage_url = f"{record_url}/coverage"
    monkeypatch.setattr(settings, "WAIVER_HMAC_ACTIVE_KEY_ID", "approval-key")
    approved = client.post(
        coverage_url, headers=admin, json=_approval_body(match.json())
    )
    assert approved.is_success and approved.json()["coverage_verified_at"], (
        approved.text
    )
    assert _roster(client, popup, admin, status="legacy")["total"] == 1

    assert _my_waiver(client, popup, portal)["attendees"][0]["status"] == "legacy"
    body = _signing_body(cutoff, _participant(attendee))
    for rejected in (
        _sign(client, popup, portal, body),
        client.post(
            f"{path}/kiosk/handoff",
            headers=_kiosk_session(client, popup, admin),
            json={
                "attendee_id": str(attendee.id),
                "version_id": cutoff["id"],
                "content_sha256": cutoff["content_sha256"],
            },
        ),
    ):
        assert (
            rejected.status_code == 409
            and rejected.json()["detail"]["code"] == "already_signed"
        )
    assert not _signatures(db, popup)
    for missing_key in ("publication-key", "approval-key", "test-key"):
        monkeypatch.setattr(
            settings,
            "WAIVER_HMAC_KEYS",
            {k: v for k, v in all_keys.items() if k != missing_key},
        )
        (unverifiable,) = _list(client, url, admin)["results"]
        assert unverifiable["coverage_verified_at"] is None
        assert unverifiable["coverage_unverifiable"] is True
        assert _roster(client, popup, admin, status="unverifiable")["total"] == 1
        assert _roster(client, popup, admin, status="legacy")["total"] == 0
        if missing_key == "publication-key":
            _assert_evidence_unverifiable(
                client.post(
                    coverage_url, headers=admin, json=_approval_body(approved.json())
                )
            )
        if missing_key == "test-key":
            assert client.get(f"{record_url}/pdf", headers=admin).status_code == 503
        monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", all_keys)
        assert _roster(client, popup, admin, status="legacy")["total"] == 1

    monkeypatch.setattr(
        settings,
        "WAIVER_HMAC_KEYS",
        {k: v for k, v in all_keys.items() if k != "approval-key"},
    )
    for rejected in (
        _sign(client, popup, portal, body),
        client.post(coverage_url, headers=admin, json=_approval_body(approved.json())),
        client.post(
            f"{record_url}/match",
            headers=admin,
            json=_match_body(approved.json(), attendee.id),
        ),
        client.post(
            f"{record_url}/reject", headers=admin, json=_reject_body(approved.json())
        ),
    ):
        _assert_evidence_unverifiable(rejected)
    reason = "Synthetic review found the imported evidence could not be verified."
    rejected = client.post(
        f"{record_url}/reject",
        headers=admin,
        json=_reject_body(approved.json()) | {"reason": f"  {reason}\n"},
    )
    assert rejected.is_success and not rejected.json()["coverage_unverifiable"]
    audit = db.exec(
        select(WaiverAuditEvent).where(
            WaiverAuditEvent.popup_id == popup.id,
            WaiverAuditEvent.event == "legacy_coverage_void",
        )
    ).one()
    assert audit.actor_user_id is not None and audit.event_metadata["reason"] == reason
    monkeypatch.setattr(settings, "WAIVER_HMAC_KEYS", all_keys)
    assert _roster(client, popup, admin, status="missing")["total"] == 1
    assert _sign(client, popup, portal, body).status_code == 201


def test_tenant_legacy_metadata_writes_do_not_clear_attendees(
    client,
    db,
    tenant_a,
    admin_token_tenant_a,
    viewer_token_tenant_a,
    archive_bucket,
    monkeypatch,
):
    popup = _popup(db, tenant_a)
    first = _attendee(db, popup, "Synthetic approved attendee")
    other = _attendee(db, popup, "Synthetic different attendee")
    db.commit()
    path = f"{BASE}/{popup.id}"
    admin = _auth(admin_token_tenant_a)
    viewer = _auth(viewer_token_tenant_a)
    _create_and_publish(client, popup, admin)
    imported = _import(
        client,
        f"{path}/legacy",
        admin,
        files=[("pdfs", ("synthetic-family.pdf", _pdf()))],
    )
    assert imported.is_success, imported.text
    record = _list(client, f"{path}/legacy", admin)["results"][0]
    record_id = UUID(record["id"])
    match_url = f"{path}/legacy/{record_id}"
    match = client.post(
        f"{match_url}/match", headers=admin, json=_match_body(record, first.id)
    )
    assert match.is_success, match.text
    approval = _approval_body(match.json())

    def write_metadata(**values):
        with _tenant_crud(db, tenant_a.id) as scoped:
            scoped.execute(
                update(WaiverLegacyRecord)
                .where(WaiverLegacyRecord.id == record_id)
                .values(**values)
            )

    with pytest.raises(ProgrammingError) as denied:
        write_metadata(coverage_verified_at=datetime.now(UTC))
    assert denied.value.orig.sqlstate == "42501"
    assert _roster(client, popup, viewer, status="legacy")["total"] == 0
    approved = client.post(f"{match_url}/coverage", headers=admin, json=approval)
    assert approved.is_success and approved.json()["coverage_verified_at"]
    monkeypatch.setattr(
        archive_bucket,
        "download_bytes",
        lambda *args, **kwargs: pytest.fail("status read a legacy PDF"),
    )
    (covered,) = _roster(client, popup, viewer, status="legacy")["results"]
    assert covered["attendee_id"] == str(first.id)
    with pytest.raises(ProgrammingError) as denied:
        write_metadata(coverage_hmac=None)
    assert denied.value.orig.sqlstate == "42501"
    with pytest.raises(ProgrammingError) as denied:
        write_metadata(matched_attendee_id=other.id)
    assert denied.value.orig.sqlstate == "42501"
    assert _roster(client, popup, viewer, status="legacy")["total"] == 1
    assert _list(client, f"{path}/legacy", admin, attendee_id=other.id)["total"] == 0


def test_pdf_structure_and_unsafe_archive_entries(
    client, db, tenant_a, archive_bucket, admin_token_tenant_a
):
    popup = _popup(db, tenant_a)
    url = f"{BASE}/{popup.id}/legacy"
    admin = _auth(admin_token_tenant_a)
    symlink = ZipInfo("symlink.pdf")
    symlink.create_system = 3
    symlink.external_attr = (stat.S_IFLNK | 0o777) << 16
    archive = _zip(
        ("synthetic-family.pdf", b"%PDF-1.7\nnot a document\n%%EOF\n"),
        (symlink, b"synthetic-family.pdf"),
        ("../traversal.pdf", b"%PDF-1.7\n%%EOF\n"),
    )
    imported = _import(
        client, url, admin, files=[("pdf_zip", ("originals.zip", archive))]
    )
    assert imported.is_success, imported.text
    assert imported.json()["pdfs_linked"] == 0
    assert imported.json()["pdf_issues"] == [
        {"file": 1, "issue": "invalid_pdf"},
        {"file": 2, "issue": "invalid_archive_entry"},
        {"file": 3, "issue": "invalid_filename"},
    ]
    assert not archive_bucket.objects


def test_zip_directory_preflight_checks_bytes_and_actual_count(monkeypatch):
    def cannot_materialize(*_args):
        pytest.fail("Preflight must reject before ZipFile materializes entries")

    monkeypatch.setattr(smartwaiver, "ZipFile", cannot_materialize)
    archive = _zip(("one.pdf", b""), ("two.pdf", b""))
    # A genuine two-entry directory whose footer count disagrees.
    mismatched = bytearray(archive)
    pack_into("<HH", mismatched, len(mismatched) - 14, 1, 1)
    with pytest.raises(HTTPException) as result:
        list(smartwaiver.read_pdfs([], BytesIO(mismatched), set()))
    assert result.value.status_code == 422
    monkeypatch.setattr(smartwaiver, "ZIP_ENTRY_LIMIT", 1)
    with pytest.raises(HTTPException) as result:
        list(smartwaiver.read_pdfs([], BytesIO(mismatched), set()))
    assert result.value.status_code == 413
    monkeypatch.setattr(smartwaiver, "ZIP_ENTRY_LIMIT", 2)
    monkeypatch.setattr(smartwaiver, "_CENTRAL_DIRECTORY_LIMIT", 80)
    with pytest.raises(HTTPException) as result:
        list(smartwaiver.read_pdfs([], BytesIO(archive), set()))
    assert result.value.status_code == 413


def test_legacy_archive_seal_rejects_substituted_link_and_provenance(
    client, db, tenant_a, archive_bucket, admin_token_tenant_a, operator_token_tenant_a
):
    popup = _popup(db, tenant_a)
    attendee = _attendee(db, popup)
    db.commit()
    url = f"{BASE}/{popup.id}/legacy"
    admin = _auth(admin_token_tenant_a)
    operator = _auth(operator_token_tenant_a)
    pdf = _pdf()
    imported = _import(
        client, url, admin, files=[("pdfs", ("synthetic-family.pdf", pdf))]
    )
    assert imported.is_success, imported.text
    first, second = db.exec(
        select(WaiverLegacyRecord).where(WaiverLegacyRecord.popup_id == popup.id)
    ).all()
    record_url = f"{url}/{first.id}"
    reviewed = next(
        row
        for row in _list(client, url, admin)["results"]
        if row["id"] == str(first.id)
    )
    match = client.post(
        f"{record_url}/match", headers=admin, json=_match_body(reviewed, attendee.id)
    )
    assert match.is_success, match.text
    original_seal = first.archive_hmac
    original_key = first.original_pdf_object_key
    original_digest = first.original_pdf_sha256
    assert original_seal and original_key and original_digest
    assert second.archive_hmac_key_id == first.archive_hmac_key_id
    assert second.archive_hmac != original_seal  # Family shares bytes, not a seal.
    # Tenant writes cannot change a matched row. Simulate damaged review
    # metadata here while leaving the archive and match otherwise verifiable.
    def current_approval():
        return _approval_body(match.json()) | {
            "expected_approval_revision": str(first.approval_revision)
        }

    original_proposals = first.proposals
    first.proposals = {"attendee_id": "not-a-proposal-list"}
    db.commit()
    _assert_evidence_unverifiable(
        client.post(
            f"{record_url}/coverage", headers=admin, json=current_approval()
        )
    )
    first.proposals = original_proposals
    first.archive_hmac = second.archive_hmac
    db.commit()
    assert client.get(f"{record_url}/pdf", headers=operator).status_code == 503
    assert (
        client.post(
            f"{record_url}/coverage", headers=admin, json=current_approval()
        ).status_code
        == 503
    )
    first.archive_hmac = original_seal
    original_data = first.source_data
    first.source_data = {**first.source_data, "event_name": "Other gathering"}
    db.commit()
    assert client.get(f"{record_url}/pdf", headers=operator).status_code == 503
    first.source_data = original_data
    replacement = _pdf("Different original")
    digest = sha256(replacement).hexdigest()
    key = f"{tenant_a.id}/waivers/{popup.id}/legacy/{digest}.pdf"
    archive_bucket.objects[key] = replacement
    first.original_pdf_object_key = key
    first.original_pdf_sha256 = digest
    db.commit()
    _assert_review_changed(
        client.post(
            f"{record_url}/coverage", headers=admin, json=current_approval()
        )
    )
    assert client.get(f"{record_url}/pdf", headers=operator).status_code == 503
    first.original_pdf_object_key = original_key
    first.original_pdf_sha256 = original_digest
    db.commit()
    assert client.get(f"{record_url}/pdf", headers=operator).content == pdf


def test_pdf_conflicts_unmatched_and_private_archive_unavailable(
    client,
    db,
    tenant_a,
    archive_bucket,
    admin_token_tenant_a,
):
    popup = _popup(db, tenant_a)
    url = f"{BASE}/{popup.id}/legacy"
    admin = _auth(admin_token_tenant_a)
    pdf = _pdf()
    archive_bucket.reject_uploads = True
    first = _import(client, url, admin, files=[("pdfs", ("synthetic-family.pdf", pdf))])
    assert first.status_code == 503, first.text
    assert _list(client, url, admin)["total"] == 0
    archive_bucket.reject_uploads = False
    first = _import(client, url, admin, files=[("pdfs", ("synthetic-family.pdf", pdf))])
    assert first.is_success, first.text
    merged = _import(
        client,
        url,
        admin,
        files=[
            ("pdfs", ("synthetic-family.pdf", _pdf("Different original"))),
            ("pdfs", ("unmatched.pdf", pdf)),
            ("pdfs", ("not an exact ID.pdf", pdf)),
        ],
    )
    assert merged.is_success, merged.text
    assert merged.json()["pdfs_not_in_csv"] == 1
    assert merged.json()["pdf_issues"] == [
        {"file": 1, "issue": "pdf_conflict"},
        {"file": 3, "issue": "invalid_filename"},
    ]
    assert list(archive_bucket.objects.values()) == [pdf]
    assert (
        _import(
            client, url, admin, files=[("pdf_zip", ("broken.zip", b"not-a-zip"))]
        ).status_code
        == 422
    )


def test_legacy_review_and_pdf_isolate_staff_roles_and_popup_scopes(
    client,
    db,
    tenant_a,
    tenant_b,
    archive_bucket,
    admin_token_tenant_a,
    admin_token_tenant_b,
    operator_token_tenant_a,
    viewer_token_tenant_a,
    superadmin_token,
    admin_api_key_factory,
):
    popup = _popup(db, tenant_a)
    literal_name = _attendee(
        db, popup, "Jamie %_Example", email="jamie-secret@example.com"
    )
    second = _attendee(db, popup, "Jamie Example")
    _attendee(db, popup, "Different Person", email="email-only@example.com")
    sibling = _popup(db, tenant_a)
    foreign = _popup(db, tenant_b)
    wrong_attendee = _attendee(db, sibling)
    foreign_attendee = _attendee(db, foreign)
    db.commit()
    url = f"{BASE}/{popup.id}/legacy"
    search_url = f"{url}/attendees/search"
    admin = _auth(admin_token_tenant_a)
    viewer = _auth(viewer_token_tenant_a)
    operator = _auth(operator_token_tenant_a)
    foreign_admin = _auth(admin_token_tenant_b)
    wrong_superadmin = {**_auth(superadmin_token), "X-Tenant-Id": str(tenant_b.id)}
    result = _import(
        client, url, admin, files=[("pdfs", ("synthetic-family.pdf", _pdf()))]
    )
    assert result.is_success, result.text
    assert archive_bucket.uploads == 1
    record = _list(client, url, admin)["results"][0]
    record_id = record["id"]
    approval = _approval_body(record) | {"expected_attendee_id": str(wrong_attendee.id)}
    _, key = admin_api_key_factory(scopes=["attendees:read"])
    api_key = {**_auth(key), "X-Tenant-Id": str(tenant_a.id)}
    for headers, expected in (
        (viewer, 403),
        (operator, 403),
        (api_key, 403),
        (foreign_admin, 404),
        (wrong_superadmin, 404),
    ):
        assert _import(client, url, headers).status_code == expected
        assert client.get(url, headers=headers).status_code == expected
        assert (
            client.post(
                search_url, headers=headers, json={"search": "jamie"}
            ).status_code
            == expected
        )
        assert (
            client.post(
                f"{url}/{record_id}/reject", headers=headers, json=_reject_body(record)
            ).status_code
            == expected
        )
        assert (
            client.post(
                f"{url}/{record_id}/coverage", headers=headers, json=approval
            ).status_code
            == expected
        )
    results = client.post(search_url, headers=admin, json={"search": " jAmIe "})
    assert results.is_success, results.text
    assert {row["attendee_id"] for row in results.json()} == {
        str(literal_name.id),
        str(second.id),
    }
    limited = client.post(
        search_url, headers=admin, json={"search": "jamie", "limit": 1}
    )
    assert limited.is_success, limited.text
    assert len(limited.json()) == 1
    literal = client.post(search_url, headers=admin, json={"search": "%_"})
    assert literal.is_success, literal.text
    assert literal.json() == [
        {"attendee_id": str(literal_name.id), "name": literal_name.name}
    ]
    by_email = client.post(search_url, headers=admin, json={"search": "email-only"})
    assert by_email.is_success, by_email.text
    assert by_email.json() == []
    for body in ({}, {"search": " "}, {"search": "jamie", "limit": 0}):
        assert client.post(search_url, headers=admin, json=body).status_code == 422
    for headers, expected in (
        (viewer, 403),
        (foreign_admin, 404),
        (wrong_superadmin, 404),
    ):
        assert (
            client.get(f"{url}/{record_id}/pdf", headers=headers).status_code
            == expected
        )
    for attendee in (wrong_attendee, foreign_attendee):
        response = client.post(
            f"{url}/{record_id}/match",
            headers=admin,
            json=_match_body(record, attendee.id),
        )
        assert response.status_code == 404, response.text
    sibling_url = f"{BASE}/{sibling.id}/legacy"
    assert (
        client.post(
            f"{sibling_url}/{record_id}/reject",
            headers=admin,
            json=_reject_body(record),
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"{sibling_url}/{record_id}/coverage", headers=admin, json=approval
        ).status_code
        == 404
    )
    assert (
        client.get(f"{sibling_url}/{record_id}/pdf", headers=operator).status_code
        == 404
    )
    assert _list(client, sibling_url, admin)["total"] == 0
    assert _import(client, sibling_url, admin).json()["imported"] == 2
    assert _list(client, sibling_url, admin, has_pdf=False)["total"] == 2


def test_import_cli_requires_scoped_admin_and_reports_rows(
    db,
    test_engine,
    tenant_a,
    admin_user_tenant_a,
    admin_user_tenant_b,
    monkeypatch,
    tmp_path,
    capsys,
):
    popup = _popup(db, tenant_a)
    path = tmp_path / "participants.csv"
    path.write_bytes(ALIAS_CSV)
    monkeypatch.setattr(import_smartwaiver, "engine", test_engine)
    base = [
        "import_smartwaiver",
        "--tenant-id",
        str(tenant_a.id),
        "--popup-id",
        str(popup.id),
    ]
    monkeypatch.setattr(
        sys,
        "argv",
        [*base, "--actor-user-id", str(admin_user_tenant_a.id), "--dry-run", str(path)],
    )
    with pytest.raises(SystemExit) as preview:
        import_smartwaiver.main()
    assert preview.value.code == 2
    assert json.loads(capsys.readouterr().out)["dry_run"]
    assert not db.exec(
        select(WaiverLegacyRecord).where(WaiverLegacyRecord.popup_id == popup.id)
    ).all()
    for user, expected in ((admin_user_tenant_b, 1), (admin_user_tenant_a, 2)):
        monkeypatch.setattr(
            sys, "argv", [*base, "--actor-user-id", str(user.id), str(path)]
        )
        with pytest.raises(SystemExit) as exc:
            import_smartwaiver.main()
        assert exc.value.code == expected
        output = capsys.readouterr()
        if expected == 1:
            assert not output.out
        else:
            report = json.loads(output.out)
            assert report["imported"] == 1 and report["invalid"] == 4
            assert "example.com" not in output.out
