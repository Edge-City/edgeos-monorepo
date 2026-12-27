"""Import a Smartwaiver Participant CSV and original PDFs into one popup."""

import argparse
import sys
from contextlib import ExitStack
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import and_, or_
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

import app.models  # noqa: F401  # Load ORM relationship targets before querying.
from app.api.shared.enums import UserRole
from app.api.user.models import Users
from app.api.waiver import crud, legacy
from app.core.db import engine


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=UUID, required=True)
    parser.add_argument("--popup-id", type=UUID, required=True)
    parser.add_argument("--actor-user-id", type=UUID, required=True)
    parser.add_argument("participant_csv", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="Check without saving.")
    originals = parser.add_mutually_exclusive_group()
    originals.add_argument("--pdf", action="append", type=Path, default=[])
    originals.add_argument("--pdf-zip", type=Path)
    args = parser.parse_args()
    try:
        with ExitStack() as stack, Session(engine) as db:
            popup = crud.get_popup(
                db, args.tenant_id, popup_id=args.popup_id, enabled=False
            )
            actor_id = db.exec(
                select(Users.id).where(
                    Users.id == args.actor_user_id,
                    col(Users.deleted).is_(False),
                    or_(
                        and_(
                            Users.tenant_id == args.tenant_id,
                            Users.role == UserRole.ADMIN,
                        ),
                        and_(
                            col(Users.tenant_id).is_(None),
                            Users.role == UserRole.SUPERADMIN,
                        ),
                    ),
                )
            ).one_or_none()
            if actor_id is None:
                raise HTTPException(
                    403, "Select an active admin for this organization."
                )
            db.expunge(popup)
            db.rollback()
            csv_file = stack.enter_context(args.participant_csv.open("rb"))
            files = [
                (path.name, stack.enter_context(path.open("rb"))) for path in args.pdf
            ]
            archive = (
                stack.enter_context(args.pdf_zip.open("rb")) if args.pdf_zip else None
            )
            report = legacy.import_smartwaiver(
                db,
                popup,
                crud.WaiverActor(user_id=actor_id),
                csv_file,
                files,
                archive,
                dry_run=args.dry_run,
            )
    except HTTPException as exc:
        parser.exit(1, f"{exc.detail}\n")
    except SQLAlchemyError:
        parser.exit(1, "The waiver database is unavailable.\n")
    except OSError:
        parser.exit(1, "An import file could not be read.\n")
    sys.stdout.write(report.model_dump_json(indent=2) + "\n")
    if report.invalid or report.pdf_issues:
        sys.exit(2)


if __name__ == "__main__":
    main()
