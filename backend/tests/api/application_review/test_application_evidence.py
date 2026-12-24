from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlmodel import col, delete

from app.api.application.models import Applications
from app.api.application.schemas import ApplicationStatus
from app.api.application_evidence.models import ApplicationEvidence
from app.api.human.models import Humans
from app.api.popup.models import Popups
from app.api.popup_reviewer.models import PopupReviewers
from app.api.sales_flow.models import SalesFlows
from app.api.sales_flow.schemas import SalesFlowReviewersMode
from app.core.security import create_access_token


def _headers(token):
    return {"Authorization": f"Bearer {token}"}


def _url(application, popup_id=None):
    return f"/api/v1/applications/{application.id}/ai-evidence?popup_id={popup_id or application.popup_id}"


@pytest.fixture
def application(db, tenant_a):
    popup = Popups(tenant_id=tenant_a.id, name="Evidence", slug=f"evidence-{uuid4()}")
    human = Humans(tenant_id=tenant_a.id, email=f"evidence-{uuid4()}@example.org")
    scope = {"tenant_id": tenant_a.id, "popup_id": popup.id}
    flow = SalesFlows(**scope, name="Apply", slug="apply")
    app = Applications(
        **scope,
        human_id=human.id,
        sales_flow_id=flow.id,
        status=ApplicationStatus.IN_REVIEW.value,
        submitted_at=datetime.now(UTC),
    )
    db.add_all([popup, human, flow, app])
    db.commit()
    try:
        yield app
    finally:
        db.rollback()
        db.exec(delete(PopupReviewers).where(col(PopupReviewers.popup_id) == popup.id))
        db.exec(delete(Applications).where(col(Applications.id) == app.id))
        db.exec(delete(SalesFlows).where(col(SalesFlows.id) == flow.id))
        db.exec(delete(Popups).where(col(Popups.id) == popup.id))
        db.exec(delete(Humans).where(col(Humans.id) == human.id))
        db.commit()


@pytest.fixture
def report(db, application):
    item = {
        "id": "F1",
        "claim": "Offers a clinic.",
        "source_title": "Application",
        "source_url": "https://example.org/clinic",
        "excerpt": "I can teach a clinic.",
        "verified": True,
    }
    question = {
        "key": "offer",
        "group": "Contribution",
        "question": "What do they offer?",
        "score": 7.5,
        "rationale": "Offers to teach.",
        "evidence_ids": ["F1"],
    }
    row = ApplicationEvidence(
        application_id=application.id,
        tenant_id=application.tenant_id,
        popup_id=application.popup_id,
        report={
            "organization": None,
            "plans": {"summary": "Teach a clinic.", "evidence_ids": ["F1"]},
            "items": [item],
            "questions": [
                question,
                {
                    "key": "delivery",
                    "group": "Initiative",
                    "question": "What have they completed?",
                    "score": None,
                    "rationale": None,
                    "evidence_ids": [],
                },
            ],
            "follow_ups": ["Which tools are needed?"],
            "rubric_version": "test-v1",
            "generated_at": "2026-12-17T09:00:00Z",
            "evidence_model": "fixture",
            "scoring_model": "fixture",
        },
    )
    db.add(row)
    db.commit()
    return row


@pytest.fixture
def enabled(db, application):
    popup = db.get(Popups, application.popup_id)
    popup.application_ai_evidence_enabled = True
    db.commit()
    return application


@pytest.mark.usefixtures("report")
def test_disabled_by_default_and_enforced_on_every_read(
    client, admin_token_tenant_a, application
):
    headers = _headers(admin_token_tenant_a)
    popup_url = f"/api/v1/popups/{application.popup_id}"
    flag = "application_ai_evidence_enabled"
    assert client.get(popup_url, headers=headers).json()[flag] is False
    assert client.get(_url(application), headers=headers).status_code == 404
    for value, expected in [(True, 200), (False, 404)]:
        result = client.patch(popup_url, headers=headers, json={flag: value})
        assert result.json()[flag] is value
        assert client.get(_url(application), headers=headers).status_code == expected


@pytest.mark.parametrize("score", [None, 0, 7.5, 10])
def test_report_is_read_only_and_unknown_is_not_zero(
    client, db, enabled, report, operator_token_tenant_a, score
):
    headers = _headers(operator_token_tenant_a)
    first, unknown = report.report["questions"]
    original = {**report.report, "questions": [{**first, "score": score}, unknown]}
    # A producer's additional data must not escape through the typed API.
    report.report = {**original, "overall": 8, "private_notes": "not for display"}
    db.commit()
    result = client.get(_url(enabled), headers=headers)
    assert result.status_code == 200
    assert result.json() == {
        **original,
        "brief": None,
        "overall": {
            "score": None,
            "scored_count": 0 if score is None else 1,
            "question_count": 2,
            "min_scored": 5,
        },
    }
    assert "no-store" in result.headers["cache-control"]
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert client.request(method, _url(enabled), headers=headers).status_code == 405


@pytest.mark.parametrize(
    "scores,scored_count,expected",
    [
        ([None] * 20, 0, None),
        ([10, 10, 10, 10, None], 4, None),
        ([0, 7, 8, 9, 10, None], 5, 6.8),
        ([0] * 5, 5, 0),
        ([6.7, 6.7, 6.7, 6.7, 6.9], 5, 6.7),
        ([6.7, 6.7, 6.7, 6.8, 6.8, 6.8], 6, 6.8),
        ([6.8] * 12 + [None] * 8, 12, 6.8),
    ],
)
def test_overall_is_computed_from_scored_questions_only(
    client, db, enabled, report, admin_token_tenant_a, scores, scored_count, expected
):
    first = report.report["questions"][0]
    stored = {
        **report.report,
        "questions": [
            {**first, "key": str(index), "score": score}
            for index, score in enumerate(scores)
        ],
        "overall": {
            "score": 10,
            "scored_count": 20,
            "question_count": 20,
            "min_scored": 1,
        },
        "aggregate": 10,
    }
    report.report = stored
    db.commit()
    response = client.get(_url(enabled), headers=_headers(admin_token_tenant_a))
    assert response.status_code == 200
    result = response.json()
    assert result["overall"] == {
        "score": expected,
        "scored_count": scored_count,
        "question_count": len(scores),
        "min_scored": 5,
    }
    assert "aggregate" not in result
    db.refresh(report)
    assert report.report == stored


def test_no_report_and_draft(client, db, enabled, admin_token_tenant_a):
    headers = _headers(admin_token_tenant_a)
    response = client.get(_url(enabled), headers=headers)
    assert response.status_code == 200
    assert response.json() is None
    enabled.status = ApplicationStatus.DRAFT.value
    db.commit()
    assert client.get(_url(enabled), headers=headers).status_code == 404


@pytest.mark.usefixtures("report")
def test_only_reviewers_with_staff_sessions(
    client,
    enabled,
    viewer_token_tenant_a,
    check_in_controller_token_tenant_a,
    admin_api_key_factory,
):
    _, key = admin_api_key_factory(scopes=["applications:read"])
    portal = create_access_token(subject=enabled.human_id, token_type="human")
    for token in (
        viewer_token_tenant_a,
        check_in_controller_token_tenant_a,
        portal,
        key,
    ):
        assert client.get(_url(enabled), headers=_headers(token)).status_code == 403
    assert client.get(_url(enabled)).status_code == 401


def test_tenant_and_popup_must_match(
    client,
    db,
    enabled,
    report,
    admin_token_tenant_a,
    admin_token_tenant_b,
    superadmin_token,
    tenant_b,
    popup_tenant_a,
):
    url = _url(enabled)
    assert client.get(url, headers=_headers(admin_token_tenant_b)).status_code == 404
    for tenant, expected in [(tenant_b.id, 404), (enabled.tenant_id, 200)]:
        headers = {**_headers(superadmin_token), "X-Tenant-Id": str(tenant)}
        assert client.get(url, headers=headers).status_code == expected
    headers = _headers(admin_token_tenant_a)
    other = _url(enabled, popup_tenant_a.id)
    assert client.get(other, headers=headers).status_code == 404
    # Even a misfiled report cannot be served using either gathering ID.
    report.popup_id = popup_tenant_a.id
    db.commit()
    assert client.get(other, headers=headers).status_code == 404
    assert client.get(url, headers=headers).json() is None


def test_override_requires_exact_flow_reviewer(
    client,
    db,
    enabled,
    report,
    operator_user_tenant_a,
    operator_token_tenant_a,
    admin_token_tenant_a,
):
    flow = db.get(SalesFlows, enabled.sales_flow_id)
    flow.reviewers_mode = SalesFlowReviewersMode.override
    assignment = PopupReviewers(
        tenant_id=enabled.tenant_id,
        popup_id=enabled.popup_id,
        user_id=operator_user_tenant_a.id,
    )
    db.add(assignment)
    db.commit()
    url = _url(enabled)
    headers = _headers(operator_token_tenant_a)
    assert client.get(url, headers=headers).status_code == 404
    assignment.sales_flow_id = flow.id
    db.commit()
    assert client.get(url, headers=headers).json() == {
        **report.report,
        "brief": None,
        "overall": {
            "score": None,
            "scored_count": 1,
            "question_count": 2,
            "min_scored": 5,
        },
    }
    assert client.get(url, headers=_headers(admin_token_tenant_a)).status_code == 404


@pytest.mark.parametrize(
    "score,refs,verified",
    [
        (True, ["F1"], True),
        ("7", ["F1"], True),
        (7.55, ["F1"], True),
        (-1, ["F1"], True),
        (11, ["F1"], True),
        (0, [], True),
        (7.5, ["missing"], True),
        (3, ["F1"], False),
    ],
)
def test_invalid_scores_are_not_served(
    client, db, enabled, report, admin_token_tenant_a, score, refs, verified
):
    data = report.report
    report.report = {
        **data,
        "items": [{**data["items"][0], "verified": verified}],
        "questions": [{**data["questions"][0], "score": score, "evidence_ids": refs}],
    }
    db.commit()
    response = client.get(_url(enabled), headers=_headers(admin_token_tenant_a))
    assert response.status_code == 500
    assert "clinic" not in response.text


@pytest.mark.parametrize("field", ["items", "questions", "follow_ups"])
def test_oversized_report_lists_are_not_served(
    client, db, enabled, report, admin_token_tenant_a, field
):
    data = report.report
    if field == "items":
        entries = [{**data[field][0], "id": str(i)} for i in range(101)]
        entries[0]["id"] = "F1"
    elif field == "questions":
        entries = [{**data[field][0], "key": str(i)} for i in range(41)]
    else:
        entries = ["What next?"] * 21
    report.report = {**data, field: entries}
    db.commit()
    response = client.get(_url(enabled), headers=_headers(admin_token_tenant_a))
    assert response.status_code == 500


@pytest.mark.parametrize(
    "section,field,length",
    [
        ("plans", "summary", 2049),
        ("items", "source_title", 257),
        ("items", "claim", 1025),
        ("items", "excerpt", 2049),
        ("items", "source_url", 2049),
        ("questions", "rationale", 1025),
        ("questions", "question", 513),
    ],
)
def test_oversized_report_text_is_not_served(
    client, db, enabled, report, admin_token_tenant_a, section, field, length
):
    data = report.report
    prefix = "https://example.org/" if field == "source_url" else ""
    value = prefix.ljust(length, "x")
    if section == "plans":
        updated = {**data[section], field: value}
    else:
        updated = [{**data[section][0], field: value}]
    report.report = {**data, section: updated}
    db.commit()
    response = client.get(_url(enabled), headers=_headers(admin_token_tenant_a))
    assert response.status_code == 500
    assert value not in response.text


def _brief(**parts):
    empty = {"who": None, "plans": None, "done": None, "missing": None}
    return {**empty, **parts}


def test_brief_is_served_with_its_citations(
    client, db, enabled, report, admin_token_tenant_a
):
    brief = _brief(
        who={"text": "Sam runs a clinic.", "evidence_ids": ["F1"]},
        missing={"text": "No teaching history found.", "evidence_ids": []},
    )
    report.report = {**report.report, "brief": brief}
    db.commit()
    response = client.get(_url(enabled), headers=_headers(admin_token_tenant_a))
    assert response.status_code == 200
    assert response.json()["brief"] == brief


@pytest.mark.parametrize(
    "brief",
    [
        _brief(who={"text": "Sam.", "evidence_ids": ["nope"]}),
        _brief(missing={"text": "Unknown.", "evidence_ids": ["nope"]}),
        _brief(plans={"text": "Plans.", "evidence_ids": []}),
        _brief(done={"text": "x" * 2049, "evidence_ids": ["F1"]}),
        _brief(who={"text": "", "evidence_ids": ["F1"]}),
    ],
)
def test_invalid_brief_is_not_served(
    client, db, enabled, report, admin_token_tenant_a, brief
):
    report.report = {**report.report, "brief": brief}
    db.commit()
    response = client.get(_url(enabled), headers=_headers(admin_token_tenant_a))
    assert response.status_code == 500
    assert "clinic" not in response.text.lower()
