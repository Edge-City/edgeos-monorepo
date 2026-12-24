"""Generate fictional Smartwaiver exports. Run from backend with uv run."""

import argparse
import csv
from contextlib import ExitStack
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from reportlab.pdfgen.canvas import Canvas

from app.api.waiver.smartwaiver import CERTIFICATION, PENDING, PHOTO_TEXT

EVENTS = ("Esmeralda", "Lanna", "Patagonia", "India", "Austin")


def generate(directory: Path, small: bool, size_mb: float) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    count = 6 if small else 3164
    with ExitStack() as stack:
        archive = stack.enter_context(ZipFile(directory / "originals.zip", "x"))
        writers = []
        for event in EVENTS[:1] if small else EVENTS:
            writer = csv.writer(
                stack.enter_context(
                    (directory / f"{event}.csv").open("x", encoding="utf-8", newline="")
                )
            )
            org = (
                "Edge Esmeralda"
                if event == "Esmeralda"
                else "Edge Institute or Edge City Ops LLC"
            )
            writer.writerow(
                [
                    "First",
                    "Last",
                    "DOB Year",
                    "DOB Month",
                    "DOB Day",
                    "Waiver Date",
                    "Waiver ID",
                    "Status",
                    "Email",
                    CERTIFICATION,
                    "Parent/Guardian First Name",
                    "Parent/Guardian Last Name",
                    CERTIFICATION,
                    "Title of Document",
                    PHOTO_TEXT.format(organization=org),
                ]
            )
            writers.append(writer)
        for i in range(count):
            index = i % len(writers)
            minor = i % 17 == 1
            pending = i == 2 if small else i % 6 == 4
            first, last = "Import Test", f"García_{i:04}"
            uid = f"synthetic_{i:04}-test"
            writers[index].writerow(
                [
                    first,
                    last,
                    2016 if minor else 1986,
                    2,
                    30 if small and i == 5 else 14,
                    "2025/02/15 06:10:41",
                    uid,
                    PENDING if pending else "Completed Online",
                    f"import-test-{i}@example.com",
                    "" if minor else "Yes",
                    "Import Guardian" if minor else "",
                    last if minor else "",
                    "Yes" if minor else "",
                    EVENTS[index],
                    "No" if minor else "Yes",
                ]
            )
            if small and i in (4, 5):
                continue
            output = BytesIO()
            doc = Canvas(output, invariant=True, pageCompression=0)
            doc.drawString(50, 700, f"Synthetic only: {first} {last} {uid}")
            if not small:
                doc.addLiteral(
                    "%" + "x" * max(0, int(size_mb * 1_000_000 / count) - 1430)
                )
            doc.save()
            archive.writestr(f"2025_02_15_{first}_{last}_{uid}.pdf", output.getvalue())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--small", action="store_true")
    parser.add_argument("--size-mb", type=float, default=205.1)
    args = parser.parse_args()
    generate(args.directory, args.small, args.size_mb)
