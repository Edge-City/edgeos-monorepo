"""Install the NY 2027 prototype text as a draft; never enable or publish it."""

import argparse
import sys
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

import app.models  # noqa: F401  # Load ORM relationship targets before querying.
from app.api.waiver import crud
from app.api.waiver.schemas import WaiverTemplateWrite
from app.core.db import engine


def create_ny_2027_draft(db: Session, tenant_id: UUID, popup_id: UUID) -> UUID:
    body = WaiverTemplateWrite.model_validate_json(
        Path(__file__).with_name("ny_2027_draft.json").read_bytes()
    )
    popup = crud.get_popup(db, tenant_id, popup_id=popup_id, enabled=False)
    draft = crud.make_template(popup, body)
    db.add(draft)
    db.flush()
    return draft.id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tenant-id", type=UUID, required=True)
    parser.add_argument("--popup-id", type=UUID, required=True)
    args = parser.parse_args()
    try:
        with Session(engine) as db:
            draft_id = create_ny_2027_draft(db, args.tenant_id, args.popup_id)
            db.commit()
    except HTTPException as exc:
        parser.exit(1, f"{exc.detail}\n")
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != "23505":
            raise
        parser.exit(
            1, "This popup already has a waiver template. No draft was replaced.\n"
        )
    sys.stdout.write(f"Draft {draft_id} created. Pending counsel review.\n")


if __name__ == "__main__":
    main()
