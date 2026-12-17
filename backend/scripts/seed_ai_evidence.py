"""Private, synthetic EdgeOS staging fixtures. Run manually, never on startup.

No arguments: create the three cases, leaving the popup switch untouched.
--application-id UUID: select one owned case for seeding or --cleanup.
--cleanup: remove only unchanged fixture rows, failing on other dependencies.
--enable-flag / --disable-flag: change the NY switch only, without seeding.
Use ENVIRONMENT=local with --expect-db NAME for loopback PostgreSQL, or
ENVIRONMENT=staging on the designated edgeos_staging Railway database.
"""

import argparse
import os
import sys
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import inspect, text
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, delete, select, update

TENANT = UUID("e31a4a5f-1218-5765-8cba-89bc09bb40c6")
POPUP = UUID("8813177b-79ab-587c-8b03-8f9b7cda3ea1")
SUBMITTED = datetime(2026, 12, 17, 9, tzinfo=UTC)

# ec-contribution-v1, frozen at c3po 475e92f. Unknown dimensions remain visible.
QUESTIONS = [
    (
        "Learning",
        "inquiry",
        "Does the person bring a specific question they want to investigate?",
    ),
    ("Learning", "experiment", "Do they propose a way to test an idea?"),
    ("Learning", "feedback", "Do they seek or use feedback to change their work?"),
    (
        "Learning",
        "synthesis",
        "Do they connect approaches from different fields to solve a problem?",
    ),
    (
        "Initiative",
        "ownership",
        "Have they taken responsibility for starting something?",
    ),
    ("Initiative", "delivery", "Have they completed a concrete piece of work?"),
    (
        "Initiative",
        "iteration",
        "Have they adapted an approach after a setback or test?",
    ),
    (
        "Initiative",
        "resourcefulness",
        "Have they found a workable solution under constraints?",
    ),
    (
        "Contribution",
        "offer",
        "What practical contribution do they offer other participants?",
    ),
    ("Contribution", "sharing", "Do they share a skill in a way others can use?"),
    (
        "Contribution",
        "usefulness",
        "Does the contribution address a specific participant need?",
    ),
    ("Contribution", "access", "Do they make it easier for newcomers to participate?"),
    ("Collaboration", "joint", "Have they built or organized something with others?"),
    ("Collaboration", "support", "Have they helped a peer make progress?"),
    ("Collaboration", "listening", "Do they adapt to the needs expressed by partners?"),
    (
        "Collaboration",
        "reciprocity",
        "Do they describe a two-way exchange with collaborators?",
    ),
    (
        "Gathering",
        "focus",
        "Is there a concrete activity they want to pursue at the gathering?",
    ),
    ("Gathering", "peers", "Is there a role for peers in the proposed activity?"),
    ("Gathering", "feasibility", "Is there a workable first step for the gathering?"),
    (
        "Gathering",
        "legacy",
        "Could the activity leave others with a reusable resource or practice?",
    ),
]


def item(key, claim, title, url=None, excerpt=None, *, verified=True):
    return {
        "id": key,
        "claim": claim,
        "source_title": title,
        "source_url": url,
        "excerpt": excerpt,
        "verified": verified,
    }


CASES = {
    "fern": {
        "name": ("Fern", "Thimble"),
        "answer": "I work at Thimble Ferry.\nIn NY I can teach a repair clinic.",
        "organization": "Thimble Ferry runs neighborhood repair clinics for broken household goods.",
        "plans": "Teach a repair clinic in NY.",
        "sources": [
            item(
                "org",
                "Thimble Ferry runs neighborhood repair clinics.",
                "Thimble Ferry · About",
                "https://example.org/thimble-ferry",
                "Our clinics help neighbors fix household goods.",
            )
        ],
        "scores": {
            "offer": (7.5, "Offers to teach a repair clinic.", ["form"]),
            "focus": (7.5, "Names one activity for NY.", ["form"]),
        },
        "ask": [
            "What should participants bring to the clinic?",
            "Which repairs would you teach first?",
        ],
    },
    "lumen": {
        "name": ("Lumen", "Quill"),
        "answer": "I helped start the Paper Lantern Atlas with two neighbors. We mapped quiet walking routes and published a pocket map. After wheelchair users tried it, we added curb cuts. In NY I want to test whether a tactile map helps newcomers navigate. On day one, pairs can walk the same block with different maps, then compare missed turns. I’ll share the print template.",
        "organization": "Paper Lantern Atlas publishes accessible neighborhood walking maps.",
        "plans": "Compare missed turns on a one-block walk using tactile and printed maps, then share a reusable template.",
        "sources": [
            item(
                "org",
                "A neighborhood team publishes accessible walking maps.",
                "Paper Lantern Atlas · Project",
                "https://example.com/lantern-atlas",
                "We publish walking maps with residents who test each route.",
            ),
            item(
                "map",
                "The second edition marks curb cuts after a field test.",
                "Pocket map · Edition two",
                "https://example.org/lantern-atlas/edition-two",
                "Wheelchair testers helped us mark curb cuts on the second edition.",
            ),
        ],
        "scores": {
            "inquiry": (
                7.5,
                "Asks whether tactile maps help newcomers navigate.",
                ["form"],
            ),
            "experiment": (10, "Compares missed turns over the same block.", ["form"]),
            "feedback": (
                10,
                "Added curb cuts after wheelchair users tested the route.",
                ["form", "map"],
            ),
            "ownership": (7.5, "Co-founded a neighborhood mapping project.", ["form"]),
            "delivery": (
                7.5,
                "Published a pocket map, now in its second edition.",
                ["form", "map"],
            ),
            "iteration": (7.5, "Revised the map after field testing.", ["form", "map"]),
            "offer": (7.5, "Will share a print template.", ["form"]),
            "joint": (7.5, "Built the atlas with two neighbors.", ["form"]),
            "focus": (10, "Proposes a walk with a measurable outcome.", ["form"]),
            "peers": (7.5, "Participants walk in pairs to compare routes.", ["form"]),
            "feasibility": (7.5, "Starts with one block on day one.", ["form"]),
            "legacy": (7.5, "The print template can be used again.", ["form"]),
        },
        "ask": [
            "How will you recruit testers who use tactile maps?",
            "Which printing equipment will you need?",
        ],
    },
    "reed": {
        "name": ("Reed", "Moonseed"),
        "answer": "I’m between projects and curious about meeting people in NY.",
        "organization": None,
        "plans": None,
        "sources": [
            item(
                "notes",
                "The project notes do not establish the applicant’s role.",
                "Moonseed notes",
                "https://example.com/moonseed-notes",
                verified=False,
            )
        ],
        "scores": {},
        "ask": ["What would you like to try with someone you meet in NY?"],
    },
}


def fixture_id(kind, key):
    return uuid5(
        NAMESPACE_URL, f"https://example.com/sdj-edgeos-ai-evidence/{kind}/{key}"
    )


def make_report(case):
    from app.api.application_evidence.schemas import ApplicationEvidencePublic

    questions = []
    for group, key, question in QUESTIONS:
        score, rationale, refs = case["scores"].get(key, (None, None, []))
        questions.append(
            {
                "group": group,
                "key": key,
                "question": question,
                "score": score,
                "rationale": rationale,
                "evidence_ids": refs,
            }
        )
    return ApplicationEvidencePublic.model_validate(
        {
            "organization": {"summary": case["organization"], "evidence_ids": ["org"]}
            if case["organization"]
            else None,
            "plans": {"summary": case["plans"], "evidence_ids": ["form"]}
            if case["plans"]
            else None,
            "items": [
                item(
                    "form",
                    case["plans"] or "No specific activity proposed.",
                    "Application · Plans for NY",
                    excerpt=case["answer"],
                ),
                *case["sources"],
            ],
            "questions": questions,
            "follow_ups": case["ask"],
            "rubric_version": "ec-contribution-v1",
            "generated_at": "2026-12-17T09:05:00Z",
            "evidence_model": "Fictional demo",
            "scoring_model": "Fictional demo",
        }
    ).model_dump(mode="json")


def require(condition):
    if not condition:
        raise SystemExit("Fixture or environment mismatch; no changes committed.")


def checked_engine(environment):
    require(environment in {"staging", "local"})
    if environment == "local":
        # EdgeOS calls local development 'dev'. Never accept a defaulted dev setting.
        os.environ["ENVIRONMENT"] = "dev"
        require(not os.environ.get("RAILWAY_PROJECT_ID"))
    else:
        require(
            os.environ.get("RAILWAY_PROJECT_ID")
            == "e11d581d-d081-454f-9092-7410cf8f0074"
        )
        require(
            os.environ.get("RAILWAY_ENVIRONMENT_ID")
            == "f5a895c2-2b08-42b0-8626-9d0d3044f0ed"
        )

    import app.models  # noqa: F401 - register all SQLModel relationships
    from app.core.db import engine

    if environment == "local":
        require(engine.url.host in {"localhost", "127.0.0.1", "::1"})
    return engine


def check_no_dependents(db, model, row_id, foreign_keys):
    # Include private staging extensions, not just the public ORM models. Never
    # let a cascading FK delete (or SET NULL) another team's data.
    quote = db.get_bind().dialect.identifier_preparer.quote
    for (schema, table), constraints in foreign_keys.items():
        for fk in constraints:
            if fk["referred_table"] != model.__tablename__:
                continue
            # Waiver references pair tenant_id with the globally unique human
            # id. Match the id by position, never the tenant shared by fixtures.
            keys = fk["referred_columns"]
            if "id" not in keys:
                raise SystemExit(
                    f"Cannot verify references from {table}; cleanup cancelled."
                )
            column = fk["constrained_columns"][keys.index("id")]
            ref = f"{quote(schema)}.{quote(table)}"
            exists = (
                db.connection()
                .execute(
                    text(f"SELECT 1 FROM {ref} WHERE {quote(column)} = :id LIMIT 1"),
                    {"id": row_id},
                )
                .first()
            )
            if exists is not None:
                raise SystemExit(
                    f"{table}.{column} still references a fixture; cleanup cancelled."
                )


def run(db, args, environment):
    from app.api.application.models import Applications
    from app.api.application.schemas import ApplicationStatus
    from app.api.application_evidence.models import ApplicationEvidence
    from app.api.human.models import Humans
    from app.api.popup.models import Popups
    from app.api.sales_flow.models import SalesFlows
    from app.api.sales_flow.schemas import SalesFlowType
    from app.api.tenant.models import Tenants

    staging = environment == "staging"
    if staging:
        expected = "edgeos_staging"
        require(args.expect_db in {None, expected})
    else:
        require(args.expect_db)
        expected = args.expect_db
    require(
        db.connection().exec_driver_sql("SELECT current_database()").scalar_one()
        == expected
    )
    tenant = select(Tenants.id).where(
        Tenants.id == TENANT,
        Tenants.slug == "edgecity",
        col(Tenants.deleted).is_(False),
    )
    if staging:
        tenant = tenant.where(Tenants.custom_domain == "edgecity-staging.ec-infra.com")
    require(db.exec(tenant.with_for_update(read=True)).one_or_none() == TENANT)
    require(
        db.exec(
            select(Popups.id)
            .where(
                Popups.id == POPUP,
                Popups.tenant_id == TENANT,
                Popups.slug == "edge-city-ny-2027",
            )
            .with_for_update()
        ).one_or_none()
        == POPUP
    )
    flow_id = db.exec(
        select(SalesFlows.id)
        .where(
            SalesFlows.tenant_id == TENANT,
            SalesFlows.popup_id == POPUP,
            col(SalesFlows.is_default).is_(True),
            SalesFlows.type == SalesFlowType.application,
        )
        .with_for_update()
    ).one()
    if args.enable_flag or args.disable_flag:
        require(args.application_id is None)
        db.exec(
            update(Popups)
            .where(col(Popups.id) == POPUP, col(Popups.tenant_id) == TENANT)
            .values(application_ai_evidence_enabled=args.enable_flag)
        )
        return []

    selected = [
        (key, case)
        for key, case in CASES.items()
        if args.application_id in (None, fixture_id("application", key))
    ]
    require(selected)
    foreign_keys = (
        inspect(db.connection()).get_multi_foreign_keys(schema="public")
        if args.cleanup
        else None
    )
    changed = []
    for key, case in selected:
        hid, aid = fixture_id("human", key), fixture_id("application", key)
        first, last = case["name"]
        person = {
            "id": hid,
            "tenant_id": TENANT,
            "first_name": first,
            "last_name": last,
            "email": f"evidence-{key}@example.com",
        }
        scope = {"tenant_id": TENANT, "popup_id": POPUP}
        application = dict(
            **scope,
            id=aid,
            human_id=hid,
            sales_flow_id=flow_id,
            status=ApplicationStatus.IN_REVIEW.value,
            submitted_at=SUBMITTED,
            custom_fields={"plans_for_ny": case["answer"]},
        )
        evidence = dict(**scope, application_id=aid, report=make_report(case))
        rows = [
            (Humans, hid, person),
            (Applications, aid, application),
            (ApplicationEvidence, aid, evidence),
        ]
        present = []
        for model, pk, expected in rows:
            current = db.get(model, pk, with_for_update=True)
            present.append(current is not None)
            if current is not None:
                require(
                    all(
                        getattr(current, name) == value
                        for name, value in expected.items()
                    )
                )
        require(all(present) or not any(present))
        if args.cleanup and all(present):
            db.exec(
                delete(ApplicationEvidence).where(
                    col(ApplicationEvidence.application_id) == aid
                )
            )
            for model, pk in ((Applications, aid), (Humans, hid)):
                check_no_dependents(db, model, pk, foreign_keys)
                db.exec(delete(model).where(col(model.id) == pk))
        elif not args.cleanup and not any(present):
            for model, _, values in rows:
                db.add(model(**values))
                db.flush()
        else:
            continue
        changed.append((hid, aid))
    return changed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--application-id", type=UUID)
    parser.add_argument("--expect-db", help="Expected database name (required locally)")
    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--cleanup", action="store_true")
    actions.add_argument("--enable-flag", action="store_true")
    actions.add_argument("--disable-flag", action="store_true")
    args = parser.parse_args()
    environment = os.environ.get("ENVIRONMENT")
    try:
        with Session(checked_engine(environment)) as db, db.begin():
            changed = run(db, args, environment)
    except ValidationError:
        # Pydantic's exception text can include connection settings.
        raise SystemExit("Invalid settings or fixture data.") from None
    except SQLAlchemyError:
        raise SystemExit(
            "Database operation failed; no fixture changes committed."
        ) from None
    for human_id, application_id in changed:
        sys.stdout.write(f"human_id={human_id} application_id={application_id}\n")


if __name__ == "__main__":
    main()
