"""Render a signed copy from the published waiver and sealed execution."""

from __future__ import annotations

import base64
from datetime import UTC, datetime
from io import BytesIO
from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING
from unicodedata import normalize
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.pdfdoc import (
    PDFArray,
    PDFDictionary,
    PDFName,
    PDFStream,
    PDFString,
)
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate

from app.api.waiver.evidence import canonical_json

if TYPE_CHECKING:
    from app.api.waiver.models import (
        WaiverSignature,
        WaiverSignatureParticipant,
        WaiverTemplateVersion,
    )


_FONT_DIR = Path(__file__).with_name("fonts")
_REGULAR = TTFont("DejaVuSans", str(_FONT_DIR / "DejaVuSans.ttf"))
_BOLD = TTFont("DejaVuSans-Bold", str(_FONT_DIR / "DejaVuSans-Bold.ttf"))
pdfmetrics.registerFont(_REGULAR)
pdfmetrics.registerFont(_BOLD)
pdfmetrics.registerFontFamily("DejaVuSans", normal="DejaVuSans", bold="DejaVuSans-Bold")

# The standard PDF Asian character collections use UCS-2. Restrict each to
# its supported repertoire rather than assuming every Han glyph exists.
_CJK = (
    ("gbk", "STSong-Light"),
    ("shift_jis", "HeiseiKakuGo-W5"),
    ("cp949", "HYSMyeongJo-Medium"),
    ("big5", "MSung-Light"),
)
for _, _name in _CJK:
    pdfmetrics.registerFont(UnicodeCIDFont(_name))


def _font_run(char: str) -> str:
    code = ord(char)
    if char == "\n" or (
        code <= 0xFFFF
        and _REGULAR.face.charToGlyph.get(code)
        and _BOLD.face.charToGlyph.get(code)
    ):
        return "base"
    if 0x3000 <= code <= 0xFFEF:
        for encoding, name in _CJK:
            try:
                char.encode(encoding)
            except UnicodeEncodeError:
                continue
            return name
    return "escape"


def _markup(text: str) -> str:
    """Render plain text without silently substituting a missing-glyph box."""
    text = normalize("NFC", text.replace("\r\n", "\n").replace("\r", "\n"))
    parts = []
    for font, chars in groupby(text, _font_run):
        if font == "escape":
            parts.extend(f"[U+{ord(c):04X}]" for c in chars)
            continue
        run = escape("".join(chars)).replace("\n", "<br/>")
        parts.append(run if font == "base" else f'<font name="{font}">{run}</font>')
    return "".join(parts)


def _timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def _answer(value: bool | None) -> str:
    return "Not recorded" if value is None else "Yes" if value else "No"


def _attach_published_content(canvas: Canvas, content: dict) -> None:
    """Preserve the exact UTF-8 snapshot even when the PDF font lacks a glyph."""
    document = canvas._doc
    name = PDFString("published-waiver.json")
    payload = canonical_json(content)
    stream = document.Reference(
        PDFStream(
            PDFDictionary(
                {
                    "Type": PDFName("EmbeddedFile"),
                    "Subtype": PDFName("application/json"),
                }
            ),
            payload,
        )
    )
    spec = document.Reference(
        PDFDictionary(
            {
                "Type": PDFName("Filespec"),
                "F": name,
                "UF": name,
                "EF": PDFDictionary({"F": stream}),
            }
        )
    )
    document.Catalog.Names = PDFDictionary(
        {
            "EmbeddedFiles": PDFDictionary({"Names": PDFArray([name, spec])}),
        }
    )


def create_pdf(
    version: WaiverTemplateVersion,
    signature: WaiverSignature,
    participants: list[WaiverSignatureParticipant],
) -> bytes:
    content = version.content
    settings = content.get("settings", {})
    output = BytesIO()
    doc = SimpleDocTemplate(
        output, pagesize=A4, title="Signed waiver", pageCompression=1
    )
    styles = getSampleStyleSheet()
    styles["BodyText"].fontName = "DejaVuSans"
    for heading_name in ("Title", "Heading1", "Heading2"):
        styles[heading_name].fontName = "DejaVuSans-Bold"
    notice_style = ParagraphStyle(
        "CounselReview", parent=styles["Heading2"], textColor=colors.HexColor("#9B1C1C")
    )
    story: list[Paragraph | Image] = []

    def text(value: str | None, style: str = "BodyText") -> None:
        if value:
            story.append(Paragraph(_markup(value), styles[style]))

    def field(label: str, value: object) -> None:
        if value is not None:
            story.append(
                Paragraph(
                    f"<b>{_markup(label)}:</b> {_markup(str(value))}",
                    styles["BodyText"],
                )
            )

    def signature_mark(kind: str, value: str) -> None:
        if kind == "typed":
            field("Typed signature", value)
        elif kind == "drawn":
            text("Drawn signature")
            image = Image(
                BytesIO(base64.b64decode(value, validate=True)),
                width=240,
                height=84,
                kind="proportional",
            )
            image.hAlign = "LEFT"
            story.append(image)
        else:
            raise ValueError("Invalid signature type")

    text(content["title"], "Title")
    if content.get("pending_counsel_review"):
        story.append(Paragraph("Pending counsel review", notice_style))
    field("Waiver version", version.version_number)
    field("Published at (UTC)", _timestamp(version.published_at))
    text(content.get("intro", ""))
    for clause in content.get("clauses", []):
        text(clause.get("heading", ""), "Heading2")
        text(clause["body"])
    text(content.get("closing", ""))
    text(content.get("esign_notice", ""))
    text(content.get("guardian_notice", ""))
    participants = sorted(participants, key=lambda p: p.attendee_id)
    prompt = content.get("photo_prompt")
    if prompt and settings.get("photo_consent_enabled"):
        heading = ParagraphStyle(
            "PhotoHeading", parent=styles["Heading2"], keepWithNext=True
        )
        story.append(Paragraph("Photo consent", heading))
        prompt_style = ParagraphStyle(
            "PhotoPrompt", parent=styles["BodyText"], keepWithNext=True
        )
        story.append(Paragraph(_markup(prompt), prompt_style))
        answer_style = ParagraphStyle(
            "PhotoAnswer",
            parent=styles["BodyText"],
            fontName="DejaVuSans-Bold",
            leftIndent=12,
            spaceAfter=6,
        )
        for participant in participants:
            answer = _answer(participant.photo_consent)
            story.append(
                Paragraph(
                    f"{_markup(participant.legal_name)}'s answer: {answer}",
                    answer_style,
                )
            )
    else:
        text(prompt)

    acknowledgments = content.get("required_acknowledgments", [])
    if acknowledgments:
        text("Acknowledgments", "Heading2")
        for acknowledgment in acknowledgments:
            text(acknowledgment["text"])
            field(
                "Answer", _answer(signature.acknowledgments.get(acknowledgment["id"]))
            )

    certificate_style = ParagraphStyle(
        "Certificate", parent=styles["Heading1"], spaceBefore=16
    )
    story.append(Paragraph("Execution certificate", certificate_style))
    field("Execution ID", signature.id)
    field("Signed at (UTC)", _timestamp(signature.created_at))
    field("Electronic signature consent (UTC)", _timestamp(signature.esign_consent_at))
    field("Source", signature.source)
    field("Signer", signature.signer_legal_name)
    field("Signer email", signature.signer_email)
    field("Guardian", signature.guardian_name)
    field("Guardian phone", signature.guardian_phone)
    if signature.guardian_name:
        field("Guardian authority confirmed", _answer(signature.guardian_attestation))
    signature_mark(signature.signature_kind, signature.signature_data)

    for participant in participants:
        text(participant.legal_name, "Heading2")
        field("Role", "Minor" if participant.role == "minor" else "Self")
        field("Attendee ID", participant.attendee_id)
        field("Date of birth", participant.date_of_birth)
        field("Age at signing", participant.age_at_signing)
        if (
            settings.get("photo_consent_enabled")
            or participant.photo_consent is not None
        ):
            field("Photo consent", _answer(participant.photo_consent))
        if participant.child_signature_kind and participant.child_signature_data:
            signature_mark(
                participant.child_signature_kind, participant.child_signature_data
            )
        field("Child signature SHA-256", participant.child_signature_sha256)

    text("Verification", "Heading2")
    field("Version ID", version.id)
    field("Published by", version.published_by)
    field("Re-signing required for prior versions", _answer(version.requires_resign))
    field("Age of majority", settings.get("majority_age"))
    field("Child signature required", _answer(settings.get("require_child_signature")))
    field("Photo consent requested", _answer(settings.get("photo_consent_enabled")))
    field("Published text and settings SHA-256", signature.content_sha256)
    field("Signer human ID", signature.signer_human_id)
    field("Staff user ID", signature.signer_user_id)
    field("IP address", signature.ip)
    field("User agent", signature.user_agent)
    field("Signature SHA-256", signature.signature_sha256)
    field("Execution SHA-256", signature.record_digest)
    field("Execution HMAC-SHA-256", signature.record_hmac)
    field("HMAC key ID", signature.hmac_key_id)
    doc.build(
        story, onFirstPage=lambda canvas, _: _attach_published_content(canvas, content)
    )
    return output.getvalue()
