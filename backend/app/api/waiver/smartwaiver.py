"""Read Smartwaiver exports without reconstructing or modifying signed evidence."""

import csv
import re
import stat
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from io import StringIO
from pathlib import PurePosixPath
from struct import Struct
from threading import BoundedSemaphore
from time import monotonic
from typing import BinaryIO, Literal
from unicodedata import normalize
from zipfile import ZIP_DEFLATED, ZIP_STORED, BadZipFile, ZipFile, ZipInfo
from zlib import error as ZlibError

from email_validator import EmailNotValidError, validate_email
from fastapi import HTTPException
from pydantic import BaseModel

from app.api.waiver.crud import age_on
from app.api.waiver.evidence import canonical_sha256

CSV_LIMIT = 5_000_000
ROW_LIMIT = 20_000
PDF_LIMIT = 24 * 1024 * 1024
ARCHIVE_LIMIT = 256 * 1024 * 1024
FILE_LIMIT = 2_000
_CENTRAL_DIRECTORY_LIMIT = 2 * 1024 * 1024
_ZIP_END = Struct("<4s4H2LH")
_ZIP_ENTRY = Struct("<4s6H3L5H2L")
_PDF_BATCH_SECONDS = 90.0
_PDF_TIMEOUT = 5.0
_PDF_WORKERS = BoundedSemaphore(2)
# No app imports, inherited environment, PDF rendering, temp files or parser diagnostics.
# Set resource limits inside the child before loading the parser (no threaded preexec_fn).
_PDF_CHECK = """
import resource
import sys
from io import BytesIO

try:
    for kind, limit in (
        (resource.RLIMIT_AS, 384 * 1024 * 1024),
        (resource.RLIMIT_CPU, 3),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(kind, (limit, limit))
    from pikepdf import Pdf
except (ImportError, OSError, ValueError):
    sys.exit(2)

with Pdf.open(BytesIO(sys.stdin.buffer.read()), attempt_recovery=False) as document:
    if document.is_encrypted or not 1 <= len(document.pages) <= 256:
        sys.exit(1)
    sys.exit(bool(document.get_warnings() or document.check_pdf_syntax()))
"""
_SOURCE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}\Z")
_ALIASES = {
    "source_waiver_id": ("Waiver ID", "WaiverID", "Signed Waiver ID", "UUID", "ID"),
    "first_name": ("First", "First Name", "Participant First Name"),
    "middle_name": ("Middle", "Middle Name", "Participant Middle Name"),
    "last_name": ("Last", "Last Name", "Participant Last Name"),
    "date_of_birth": ("Date of Birth", "DOB", "Birthday"),
    "signed_at": (
        "Date Completed (UTC)",
        "Created On",
        "Signed At",
        "Timestamp",
        "Date",
    ),
    "photo_consent": ("Consent to Photographing and Recording", "Photo Consent"),
    "guardian_name": (
        "Guardian Name",
        "Guardian",
        "Parent Name",
        "Parent/Guardian Name",
    ),
    "guardian_first": ("Parent/Guardian First Name", "Guardian First Name"),
    "guardian_middle": ("Parent/Guardian Middle Name", "Guardian Middle Name"),
    "guardian_last": ("Parent/Guardian Last Name", "Guardian Last Name"),
    "email": ("Email", "Email Address", "Participant Email"),
    "event_name": ("Event Name", "Event"),
    "template_name": (
        "Title of Document",
        "Waiver Title",
        "Template Name",
        "Waiver Name",
        "Title",
    ),
    "source_status": ("Status", "Waiver Status"),
}
_REQUIRED = (
    "source_waiver_id",
    "first_name",
    "last_name",
    "date_of_birth",
    "signed_at",
)


class LegacyParticipant(BaseModel):
    first_name: str
    middle_name: str | None = None
    last_name: str
    date_of_birth: date
    signed_at: datetime
    photo_consent: bool | None = None
    guardian_name: str | None = None
    email: str | None = None
    event_name: str | None = None
    template_name: str | None = None
    source_status: str | None = None

    @property
    def participant_key(self) -> str:
        return canonical_sha256(
            [
                normalized_name(part)
                for part in (self.first_name, self.middle_name or "", self.last_name)
            ]
            + [self.date_of_birth.isoformat()]
        )


class LegacyRowResult(BaseModel):
    row: int
    outcome: Literal["imported", "duplicate", "invalid"]
    issue: str | None = None


class LegacyPDFIssue(BaseModel):
    file: int
    issue: Literal[
        "invalid_filename",
        "no_participant_row",
        "duplicate_pdf",
        "invalid_pdf",
        "invalid_archive_entry",
        "pdf_conflict",
    ]


@dataclass(frozen=True, slots=True)
class ImportRow:
    row: int
    source_id: str
    participant: LegacyParticipant


def normalized_name(value: str) -> str:
    return " ".join(normalize("NFKC", value).casefold().split())


def _header(value: str) -> str:
    return " ".join(value.casefold().replace("_", " ").split())


def _dob(value: str) -> date:
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
        if re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", value):
            return datetime.strptime(value, "%m/%d/%Y").date()
    except ValueError:
        pass
    raise ValueError("invalid_date_of_birth")


def _signed_at(value: str) -> datetime:
    value = re.sub(r"^(\d{4})/(\d{2})/(\d{2})", r"\1-\2-\3", value)
    try:
        if not re.match(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}", value):
            raise ValueError
        signed_at = datetime.fromisoformat(value)
        return (
            signed_at.replace(tzinfo=UTC)
            if signed_at.tzinfo is None
            else signed_at.astimezone(UTC)
        )
    except (ValueError, OverflowError):
        raise ValueError("invalid_signed_at") from None


def _participant(values: dict[str, str]) -> LegacyParticipant:
    if any(len(value) > 512 or "\0" in value for value in values.values()):
        raise ValueError("invalid_field")
    if not _SOURCE_ID.fullmatch(values["source_waiver_id"]):
        raise ValueError("invalid_waiver_id")
    if not values["first_name"] or not values["last_name"]:
        raise ValueError("missing_name")
    dob = _dob(values["date_of_birth"])
    signed_at = _signed_at(values["signed_at"])
    if signed_at > datetime.now(UTC):
        raise ValueError("invalid_signed_at")
    if not 0 <= age_on(dob, signed_at.date()) <= 125:
        raise ValueError("invalid_date_of_birth")
    email = values["email"] or None
    if email:
        try:
            email = validate_email(email, check_deliverability=False).normalized
        except EmailNotValidError:
            raise ValueError("invalid_email") from None
    consent = values["photo_consent"].casefold()
    if consent in {"yes", "true", "1"}:
        photo_consent = True
    elif consent in {"no", "false", "0"}:
        photo_consent = False
    elif consent in {"", "n/a", "unknown"}:
        photo_consent = None
    else:
        raise ValueError("invalid_photo_consent")
    guardian = values["guardian_name"] or " ".join(
        values[field]
        for field in ("guardian_first", "guardian_middle", "guardian_last")
        if values[field]
    )
    return LegacyParticipant(
        first_name=values["first_name"],
        middle_name=values["middle_name"] or None,
        last_name=values["last_name"],
        date_of_birth=dob,
        signed_at=signed_at,
        photo_consent=photo_consent,
        guardian_name=guardian or None,
        email=email,
        event_name=values["event_name"] or None,
        template_name=values["template_name"] or None,
        source_status=values["source_status"] or None,
    )


def read_csv(source: BinaryIO) -> list[ImportRow | LegacyRowResult]:
    data = source.read(CSV_LIMIT + 1)
    if len(data) > CSV_LIMIT:
        raise HTTPException(413, "Participant CSV is too large.")
    try:
        reader = csv.reader(StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
        headers = [_header(value) for value in next(reader, [])]
        if len(set(headers)) != len(headers):
            raise HTTPException(422, "Participant CSV has duplicate headers.")
        indices = {header: idx for idx, header in enumerate(headers)}
        columns = {
            field: next(
                (
                    indices[_header(alias)]
                    for alias in aliases
                    if _header(alias) in indices
                ),
                None,
            )
            for field, aliases in _ALIASES.items()
        }
        missing = [_ALIASES[field][0] for field in _REQUIRED if columns[field] is None]
        if missing:
            raise HTTPException(422, f"Missing CSV columns: {', '.join(missing)}.")
        rows: list[ImportRow | LegacyRowResult] = []
        while True:
            row = reader.line_num + 1
            cells = next(reader, None)
            if cells is None:
                return rows
            if not any(cell.strip() for cell in cells):
                continue
            if len(rows) >= ROW_LIMIT:
                raise HTTPException(413, "Participant CSV has too many rows.")
            if len(cells) != len(headers):
                rows.append(
                    LegacyRowResult(
                        row=row, outcome="invalid", issue="wrong_column_count"
                    )
                )
                continue
            values = {
                key: cells[idx].strip() if idx is not None else ""
                for key, idx in columns.items()
            }
            try:
                participant = _participant(values)
            except ValueError as exc:
                rows.append(LegacyRowResult(row=row, outcome="invalid", issue=str(exc)))
            else:
                rows.append(ImportRow(row, values["source_waiver_id"], participant))
    except UnicodeDecodeError:
        raise HTTPException(422, "Participant CSV must be UTF-8.") from None
    except csv.Error:
        raise HTTPException(422, f"Invalid CSV near line {reader.line_num}.") from None


def _pdf_id(name: str) -> str | None:
    path = PurePosixPath(name.replace("\\", "/"))
    if "\0" in name or ":" in name or path.is_absolute() or ".." in path.parts:
        return None
    if path.suffix.lower() == ".pdf" and _SOURCE_ID.fullmatch(path.stem):
        return path.stem
    return None


def _preflight_zip(archive: BinaryIO) -> None:
    length = archive.seek(0, 2)
    if length > ARCHIVE_LIMIT:
        raise HTTPException(413, "PDF archive is too large.")
    tail_start = max(0, length - _ZIP_END.size - 65_535 - 20)
    archive.seek(tail_start)
    tail = archive.read(length - tail_start)
    end = tail.rfind(b"PK\x05\x06")
    if end < 0 or len(tail) - end < _ZIP_END.size:
        raise BadZipFile
    _, disk, cd_disk, disk_entries, count, size, offset, comment = _ZIP_END.unpack_from(
        tail, end
    )
    if count > FILE_LIMIT or size > _CENTRAL_DIRECTORY_LIMIT:
        raise HTTPException(413, "PDF archive directory is too large.")
    # Only ordinary single-disk ZIPs are needed within the upload limits. Reject
    # Zip64 locators and prepended data so ZipFile uses exactly these bounds.
    if (
        disk
        or cd_disk
        or disk_entries != count
        or end + _ZIP_END.size + comment != len(tail)
        or (end >= 20 and tail[end - 20 : end - 16] == b"PK\x06\x07")
        or offset + size != tail_start + end
    ):
        raise BadZipFile
    archive.seek(offset)
    directory = archive.read(size)
    if len(directory) != size:
        raise BadZipFile
    # Don't trust the EOCD entry count: walk the actual central directory
    # without allocating ZipInfo for any member.
    cursor = actual = 0
    while cursor < size:
        if size - cursor < _ZIP_ENTRY.size:
            raise BadZipFile
        entry = _ZIP_ENTRY.unpack_from(directory, cursor)
        if entry[0] != b"PK\x01\x02" or entry[13]:
            raise BadZipFile
        cursor += _ZIP_ENTRY.size + sum(entry[10:13])
        actual += 1
        if actual > FILE_LIMIT:
            raise HTTPException(413, "Too many PDF archive entries.")
    if cursor != size or actual != count:
        raise BadZipFile
    archive.seek(0)


def _is_structural_pdf(pdf: bytes, budget: float) -> bool:
    if not pdf.startswith(b"%PDF-") or not pdf[-1024:].rstrip().endswith(b"%%EOF"):
        return False
    if not _PDF_WORKERS.acquire(blocking=False):
        raise HTTPException(503, "PDF validation is busy.")
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _PDF_CHECK],
            input=pdf,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env={"PATH": ""},
            cwd="/",
            timeout=min(_PDF_TIMEOUT, budget),
            check=False,
        )
        if result.returncode == 2:
            raise HTTPException(503, "PDF validation is unavailable.")
        return result.returncode == 0
    except subprocess.TimeoutExpired:
        return False
    except OSError:
        raise HTTPException(503, "PDF validation is unavailable.") from None
    finally:
        _PDF_WORKERS.release()


def _zip_mode(entry: ZipInfo) -> int:
    return stat.S_IFMT(entry.external_attr >> 16)


def read_pdfs(
    files: Sequence[tuple[str, BinaryIO]],
    archive: BinaryIO | None,
    source_ids: set[str],
) -> Iterator[tuple[int, str, bytes] | LegacyPDFIssue]:
    if archive is not None and files:
        raise HTTPException(422, "Upload PDFs or a ZIP, not both.")
    try:
        if archive is None:
            if len(files) > FILE_LIMIT:
                raise HTTPException(413, "Too many PDF files.")
            lengths = []
            for _, stream in files:
                lengths.append(stream.seek(0, 2))
                stream.seek(0)
            yield from _pdf_entries(files, lengths, None, source_ids)
        else:
            _preflight_zip(archive)
            with ZipFile(archive) as zipped:
                entries = zipped.infolist()
                pdfs = [
                    (entry.orig_filename, entry)
                    for entry in entries
                    if not entry.filename.startswith("__MACOSX/")
                    and not (entry.is_dir() and _zip_mode(entry) in (0, stat.S_IFDIR))
                ]
                yield from _pdf_entries(
                    pdfs, [entry.file_size for _, entry in pdfs], zipped, source_ids
                )
    except (BadZipFile, OSError, ValueError):
        raise HTTPException(422, "Invalid PDF archive.") from None


def _pdf_entries(
    entries: Sequence[tuple[str, BinaryIO | ZipInfo]],
    lengths: list[int],
    zipped: ZipFile | None,
    source_ids: set[str],
) -> Iterator[tuple[int, str, bytes] | LegacyPDFIssue]:
    if len(entries) > FILE_LIMIT or sum(lengths) > ARCHIVE_LIMIT:
        raise HTTPException(413, "PDF archive is too large.")
    ids = [_pdf_id(name) for name, _ in entries]
    duplicates = Counter(ids)
    remaining = _PDF_BATCH_SECONDS
    for index, ((_, entry), size, source_id) in enumerate(
        zip(entries, lengths, ids, strict=True), 1
    ):
        if isinstance(entry, ZipInfo) and (
            entry.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
            or _zip_mode(entry) not in (0, stat.S_IFREG)
            or entry.is_dir()
            or entry.flag_bits & 1
        ):
            issue = "invalid_archive_entry"
        elif source_id is None:
            issue = "invalid_filename"
        elif duplicates[source_id] > 1:
            issue = "duplicate_pdf"
        elif source_id not in source_ids:
            issue = "no_participant_row"
        elif size > PDF_LIMIT:
            issue = "invalid_pdf"
        else:
            if remaining <= 0:
                raise HTTPException(413, "PDF validation budget exceeded.")
            started = monotonic()
            try:
                if isinstance(entry, ZipInfo):
                    assert zipped is not None
                    with zipped.open(entry) as stream:
                        pdf = stream.read(size + 1)
                else:
                    pdf = entry.read(size + 1)
                valid = len(pdf) == size and _is_structural_pdf(
                    pdf, max(0.001, remaining - (monotonic() - started))
                )
            except (
                BadZipFile,
                EOFError,
                OSError,
                RuntimeError,
                NotImplementedError,
                ZlibError,
            ):
                valid = False
            remaining -= monotonic() - started
            if remaining <= 0:
                raise HTTPException(413, "PDF validation budget exceeded.")
            if valid:
                yield index, source_id, pdf
                continue
            issue = "invalid_pdf"
        yield LegacyPDFIssue(file=index, issue=issue)
