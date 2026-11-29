"""L539/L541 staff reads over a retired score.

The reviewer profile dimension bias leaves out a session whose served score is retired and counts it in
retired_score_excluded_count. Every submission read mode refuses a retired session, as its rating does. The
employer report detail of a Task 2 whose Task 1 score is retired serves no retired score, so it answers. Synthetic
data only.
"""

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from helpers import create_frozen_session, persist_scored_result, steps_score
from retired_rows import store_retired_score
from retired_rows import detail as retired_detail
from test_retired_copies_reads import _other_tenant
from test_retired_reads_candidate_runs import retired_run as retired_run
from test_retired_reads_exports import _refused

from app.db.router import get_session_for_tenant
from app.models.entities import SubmissionReviewModel
from app.repositories.runtime import scoring_repository
from app.schemas.contracts import Interpretation, Report, ReviewQueueItem

# Shared protocol classification is pinned on all values in test_retired_scoring_protocols.
CONSUMER_PROTOCOLS = ("moves_v1", None)


def _steps_session(**kwargs):
    session = create_frozen_session(status="scored", **kwargs)
    score = steps_score(session.id)
    persist_scored_result(session.id, score, report=Report(
        session_id=session.id, score_result=score, interpretation=Interpretation(summary="Synthetic summary.")))
    return session


def _review(session_id, reviewer_id, *, tenant_id="tenant_a"):
    """A rating stored before the session's score was retired; the API refuses a new one."""
    now = datetime.now(timezone.utc)
    with get_session_for_tenant(tenant_id) as db:
        db.add(SubmissionReviewModel(
            id=str(uuid4()), tenant_id=tenant_id, session_id=str(session_id), reviewer_id=reviewer_id,
            review_mode="blind_calibration", decision="approved", dimension_scores=[
                {"name": "Discernment", "weight": 100, "score": 3.0}],
            composite_score=3.0, created_at=now, updated_at=now,
        ))
        db.commit()


@pytest.mark.parametrize("protocol", CONSUMER_PROTOCOLS)
def test_the_reviewer_profile_counts_a_retired_session_apart_from_dimension_bias(client, reviewer_headers, protocol):
    live = _steps_session()
    _review(live.id, "hiring_specialist_1")
    retired = create_frozen_session(status="scored")
    store_retired_score(retired.id, protocol=protocol)
    _review(retired.id, "hiring_specialist_1")
    # The same reviewer id in another tenant rates a retired session there; it stays out of this tenant's count.
    other_headers = _other_tenant()
    foreign = create_frozen_session(tenant_id="tenant_b", status="scored")
    store_retired_score(foreign.id, protocol=protocol, tenant_id="tenant_b")
    _review(foreign.id, "hiring_specialist_1", tenant_id="tenant_b")

    profile = client.get("/v1/employer/reviewers/hiring_specialist_1", headers=reviewer_headers)

    assert profile.status_code == 200, profile.text
    payload = profile.json()
    assert [(row["label"], row["n"]) for row in payload["dim_bias"]] == [("Discernment", 1)]
    assert payload["retired_score_excluded_count"] == 1
    assert payload["queue"]["done_count"] == 2
    foreign_profile = client.get("/v1/employer/reviewers/hiring_specialist_1", headers=other_headers)
    assert foreign_profile.status_code == 200, foreign_profile.text
    assert (foreign_profile.json()["dim_bias"], foreign_profile.json()["retired_score_excluded_count"]) == ([], 1)


@pytest.mark.parametrize("path", ["queued", "rated_twice"])
def test_every_submission_read_mode_refuses_a_retired_session(client, admin_headers, retired_run, path):
    session_id, protocol = retired_run["session_id"], retired_run["protocol"]
    if path == "queued":
        scoring_repository.save_review_item(ReviewQueueItem(
            session_id=session_id, tenant_id="tenant_a", reason="mandatory_review_policy", created_by="test"))
    else:
        # Two stored ratings close the calibration follow-up, so the read builds the item from the ratings.
        _review(session_id, "rater_one")
        _review(session_id, "rater_two")
    url = f"/v1/submissions/{session_id}"

    # The blind page refuses because its rating refuses (L539). Adjudication refuses before it counts the ratings.
    # A queued item reads the score column; an item built from the ratings reads the report dump.
    expected = retired_detail(protocol, dump=path != "queued")
    for mode in ("blind_calibration", "assisted_adjudication", "assisted_review"):
        _refused(client.get(url, headers=admin_headers, params={"review_mode": mode}), expected)
    assert client.get(url, headers=_other_tenant(), params={"review_mode": "blind_calibration"}).status_code == 404


@pytest.mark.parametrize("protocol", CONSUMER_PROTOCOLS)
def test_a_task2_report_detail_reads_when_its_task1_score_is_retired(client, admin_headers, protocol):
    task1 = create_frozen_session(status="scored")
    store_retired_score(task1.id, protocol=protocol)
    task2 = _steps_session(policy={"source_session_id": str(task1.id)})

    detail = client.get(f"/v1/employer/reports/{task2.id}", headers=admin_headers)

    assert detail.status_code == 200, detail.text
    # A retired Task 1 score gives no delta to compute.
    assert detail.json()["evidence_summary"]["attempt_2_delta_count"] == 0
    _refused(client.get(f"/v1/employer/reports/{task1.id}", headers=admin_headers), retired_detail(protocol, dump=True))
    assert client.get(f"/v1/employer/reports/{task2.id}", headers=_other_tenant()).status_code == 404


@pytest.mark.parametrize("protocol", CONSUMER_PROTOCOLS)
def test_the_assisted_submission_read_of_a_task2_answers_when_its_task1_score_is_retired(
        client, admin_headers, protocol):
    task1 = create_frozen_session(status="scored")
    store_retired_score(task1.id, protocol=protocol)
    # A workspace session, so the assisted telemetry checks the attempt-2 delta against Task 1.
    task2 = _steps_session(policy={"source_session_id": str(task1.id), "workspace_runtime": "candidate_workspace"})
    scoring_repository.save_review_item(ReviewQueueItem(
        session_id=task2.id, tenant_id="tenant_a", reason="mandatory_review_policy", created_by="test"))
    url = f"/v1/submissions/{task2.id}"

    read = client.get(url, headers=admin_headers)

    assert read.status_code == 200, read.text
    assert read.json()["review_mode"] == "assisted_review"
    assert "PRO Intake artifact opens" in {row["label"] for row in read.json()["telemetry"]}
    assert client.get(url, headers=_other_tenant()).status_code == 404


def test_a_task2_report_detail_counts_the_delta_of_a_steps_task1(client, admin_headers):
    task1 = _steps_session()
    task2 = _steps_session(policy={"source_session_id": str(task1.id)})

    detail = client.get(f"/v1/employer/reports/{task2.id}", headers=admin_headers)

    assert detail.status_code == 200, detail.text
    assert detail.json()["evidence_summary"]["attempt_2_delta_count"] == 1
