"""Served feedback is fixed independently of client display observations."""

import hashlib
from uuid import UUID, uuid4

import pytest

from app.db.router import get_session_for_tenant
from app.events.scoring_evidence import scoring_evidence_projection
from app.repositories.feedback_content import retain_feedback_content
from app.services.feedback_instances import first_served_feedback
from app.repositories.runtime import scoring_repository, session_repository
from app.schemas.contracts import AssessmentDebrief
from test_feedback_reaction import _score, _submit, submitted_assessment_session as _session_fixture

submitted_assessment_session = _session_fixture


def _events(session_id, event_type):
    return [e for e in session_repository.list_events(session_id) if e["event_type"] == event_type]


def _serve(client, context):
    _submit(client, context)
    _score(context["session_id"])
    response = client.get(f"/v1/assessment-sessions/{context['session_id']}/debrief", headers=context["headers"])
    assert response.status_code == 200, response.text
    return response.json()


def test_debrief_messages_do_not_scan_other_sessions(client, submitted_assessment_session, monkeypatch):
    from helpers import create_frozen_session
    from app.services.candidate_workspace import workspace_service
    from app.repositories.store import store

    context = submitted_assessment_session
    other = create_frozen_session(status="active")
    workspace_service.append_message(
        session_id=context["session_id"], role="candidate", body="Target message", created_by_actor="candidate",
    )
    workspace_service.append_message(
        session_id=str(other.id), role="candidate", body="Other message", created_by_actor="candidate",
    )
    _submit(client, context)
    _score(context["session_id"])

    def reject_scan():
        raise AssertionError("debrief must not scan all messages")

    monkeypatch.setattr(store.candidate_workspace_messages, "values", reject_scan)
    response = client.get(f"/v1/assessment-sessions/{context['session_id']}/debrief", headers=context["headers"])
    assert response.status_code == 200, response.text


def test_debrief_serves_no_model_confidence_of_its_stored_score(client, submitted_assessment_session):
    from app.schemas.score_protocols import STEPS_CONFIDENCE
    from confidence_scan import confidence_leaks, stored_confidences

    payload = _serve(client, submitted_assessment_session)
    # The stored score row holds a confidence value, so an empty scan shows the serving path drops it.
    assert stored_confidences(submitted_assessment_session["session_id"]) == [STEPS_CONFIDENCE]
    assert payload["overall_score_out_of_5"] == 4 and len(payload["fluency_sections"]) == 4
    assert confidence_leaks(payload) == []


def test_debrief_reads_stored_sections_with_retired_fields(client, submitted_assessment_session):
    context = submitted_assessment_session
    session_id = UUID(context["session_id"])
    _submit(client, context)
    _score(session_id)

    receipt, content = first_served_feedback(tenant_id="tenant_a", session_id=session_id)
    stored_sections = content["debrief"]["fluency_sections"]
    stored_sections[0].update(what_you_did_well="", ways_to_improve=[], highlights=[])
    with get_session_for_tenant("tenant_a") as db:
        assert retain_feedback_content(
            db, tenant_id="tenant_a", session_id=str(session_id), instance_id=receipt["instance_id"], content=content,
        )
        db.commit()

    response = client.get(f"/v1/assessment-sessions/{session_id}/debrief", headers=context["headers"])
    assert response.status_code == 200, response.text
    payload = response.json()
    validated = AssessmentDebrief.model_validate({**payload, "fluency_sections": stored_sections})
    assert payload["fluency_sections"] == validated.model_dump(mode="json")["fluency_sections"]
    assert first_served_feedback(tenant_id="tenant_a", session_id=session_id)[1] == content


def test_serve_freezes_feedback_and_uptake_before_rescore(client, submitted_assessment_session, monkeypatch):
    context = submitted_assessment_session
    served = _serve(client, context)
    instance_id = served["feedback_instance_id"]
    assert UUID(instance_id).version == 4
    session_id = context["session_id"]
    event = _events(session_id, "feedback_instance_served")[0]
    payload = event["payload"]
    assert payload["instance_id"] == instance_id
    assert payload["score_run_id"] == str(scoring_repository.get_report(session_id).score_result.score_run_id)
    assert "report_id" not in payload  # Reports have a session key, no independent report ID.
    assert payload["copy_version"] == "v0.1.19"
    assert payload["feedback_condition"] == "ai_feedback"
    assert event["trust_class"] == "server_authoritative"
    session = session_repository.get_session(session_id)
    original = first_served_feedback(tenant_id=session.tenant_id, session_id=session.id)[1]["text"]
    assert payload["content_sha256"] == hashlib.sha256(original.encode()).hexdigest()
    assert original not in str(payload)
    monkeypatch.setattr("app.services.feedback_instances.FEEDBACK_COPY_VERSION", "next-copy")
    _score(session_id, levels={"description": 1, "delegation": 2, "discernment": 5, "diligence": 1})
    assert first_served_feedback(tenant_id=session.tenant_id, session_id=session.id)[1]["text"] == original
    refreshed = client.get(f"/v1/assessment-sessions/{session_id}/debrief", headers=context["headers"])
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["feedback_instance_id"] == instance_id
    assert refreshed.json()["fluency_sections"] == served["fluency_sections"]
    assert len(_events(session_id, "feedback_instance_served")) == 1
    assert _events(session_id, "feedback_instance_served")[0]["payload"]["copy_version"] == "v0.1.19"


def test_unserved_score_has_no_served_instance(client, submitted_assessment_session):
    from app.schemas.contracts import Interpretation, Report
    from helpers import persist_scored_result, steps_score

    context = submitted_assessment_session
    _submit(client, context)
    score = steps_score(UUID(context["session_id"]))
    persist_scored_result(score.session_id, score, report=Report(
        session_id=score.session_id, score_result=score, interpretation=Interpretation(summary="Synthetic summary.")))
    response = client.get(f"/v1/assessment-sessions/{context['session_id']}/debrief", headers=context["headers"])
    assert response.status_code == 409, response.text
    assert _events(context["session_id"], "feedback_instance_served") == []


@pytest.mark.parametrize("failure_code", ["render_failed", "content_missing", "unknown"])
def test_display_failure_then_refresh_is_idempotent_and_not_scoring(
    client, submitted_assessment_session, failure_code,
):
    context = submitted_assessment_session
    served = _serve(client, context)
    url = f"/v1/sessions/{context['session_id']}/feedback-instance/{served['feedback_instance_id']}/displayed"
    for body in (
        {"outcome": "failed", "failure_code": failure_code},
        {"outcome": "failed", "failure_code": "unknown"},
        {"outcome": "displayed"},
        {"outcome": "displayed"},
    ):
        response = client.post(url, headers=context["headers"], json=body)
        assert response.status_code == 204, response.text
        assert response.content == b""
    events = _events(context["session_id"], "feedback_instance_displayed")
    assert [e["payload"]["outcome"] for e in events] == ["failed", "displayed"]
    assert events[0]["payload"]["failure_code"] == failure_code
    assert all(e["payload"]["displayed_at"] for e in events)
    assert all(e["trust_class"] == "client_observed" for e in events)
    assert scoring_evidence_projection(events + _events(context["session_id"], "feedback_instance_served")) == []


@pytest.mark.parametrize(
    "body",
    [
        {"outcome": "read"},
        {"outcome": "failed", "failure_code": "private free text"},
        {"outcome": "displayed", "displayed_at": "2000-01-01"},
        {"outcome": "displayed", "failure_code": "render_failed"},
    ],
)
def test_display_rejects_noncontract_payload(client, submitted_assessment_session, body):
    context = submitted_assessment_session
    response = client.post(
        f"/v1/sessions/{context['session_id']}/feedback-instance/{uuid4()}/displayed",
        headers=context["headers"],
        json=body,
    )
    assert response.status_code == 422, response.text


def test_display_requires_instance_served_to_session(client, submitted_assessment_session):
    context = submitted_assessment_session
    response = client.post(
        f"/v1/sessions/{context['session_id']}/feedback-instance/{uuid4()}/displayed",
        headers=context["headers"],
        json={"outcome": "displayed"},
    )
    assert response.status_code == 404, response.text
    assert _events(context["session_id"], "feedback_instance_displayed") == []


@pytest.mark.parametrize("release_tag", ["v9.9.9"])
def test_concurrent_serves_keep_one_instance_and_retained_body(client, submitted_assessment_session, monkeypatch, release_tag):
    from concurrent.futures import ThreadPoolExecutor
    from app.core.principal_context import PrincipalContext, with_principal
    from app.services.feedback_instances import serve_feedback_instance, first_served_feedback
    from app.core.config import get_settings
    from helpers import persist_scored_result, steps_score

    context = submitted_assessment_session
    monkeypatch.setattr(get_settings(), "release_tag", release_tag)
    _submit(client, context)
    session_id = UUID(context["session_id"])
    score = persist_scored_result(session_id, steps_score(session_id))

    def serve(text):
        with with_principal(
            PrincipalContext(tenant_id="tenant_a", user_id="test", actor_type="staff", roles=("admin",))
        ):
            return serve_feedback_instance(
                session_id=session_id,
                tenant_id="tenant_a",
                score=score,
                feedback_condition="ai_feedback",
                content={"text": text, "debrief": {"scoring_protocol": "steps_v1"}},
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(serve, ["First renderer", "Second renderer"]))
    assert results[0] == results[1]
    assert len(_events(session_id, "feedback_instance_served")) == 1
    assert first_served_feedback(tenant_id="tenant_a", session_id=session_id)[1] == results[0][1]
    assert _events(session_id, "feedback_instance_served")[0]["payload"]["copy_version"] == "v0.1.19"


def test_display_rejects_wrong_candidate_and_other_session(client, submitted_assessment_session):
    from app.core.security import issue_access_token
    from helpers import create_frozen_session

    context = submitted_assessment_session
    served = _serve(client, context)
    token = issue_access_token(role="candidate", tenant_id="tenant_a", user_id="another_candidate").access_token
    response = client.post(
        f"/v1/sessions/{context['session_id']}/feedback-instance/{served['feedback_instance_id']}/displayed",
        headers={"Authorization": f"Bearer {token}"},
        json={"outcome": "displayed"},
    )
    assert response.status_code == 404, response.text
    session = session_repository.get_session(context["session_id"])
    other = create_frozen_session(candidate_id=session.candidate_id)
    response = client.post(
        f"/v1/sessions/{other.id}/feedback-instance/{served['feedback_instance_id']}/displayed",
        headers=context["headers"],
        json={"outcome": "displayed"},
    )
    assert response.status_code == 404, response.text


@pytest.mark.parametrize("written, partial_failure", [(True, False), (False, False), (False, True)])
def test_display_receipt_counts_served_lines(
    client, submitted_assessment_session, monkeypatch, written, partial_failure,
):
    import steps_served
    from app.schemas.contracts import FeedbackLine

    original = steps_served.steps_content

    def with_lines(*args, **kwargs):
        content = original(*args, **kwargs)
        debrief = content["debrief"]
        debrief["card_check"]["status"] = "ok"
        if partial_failure:
            debrief["card_check"]["failed_dimensions"] = ["description"]
            return content
        line = FeedbackLine(move_id=None, line="Synthetic action.", quote=None, observation=None,
                            why="Synthetic reason.", try_message=None, is_top_tip=False)
        debrief["fluency_sections"][0]["did_well"].append(line.model_dump())
        debrief["fluency_sections"][1]["improve"].append(line.model_dump())
        return content

    if written or partial_failure:
        monkeypatch.setattr(steps_served, "steps_content", with_lines)
    context = submitted_assessment_session
    served = _serve(client, context)
    url = f"/v1/sessions/{context['session_id']}/feedback-instance/{served['feedback_instance_id']}/displayed"
    assert client.post(url, headers=context["headers"], json={"outcome": "displayed"}).status_code == 204
    event, = _events(context["session_id"], "feedback_instance_displayed")
    counts = {s["key"]: {"praise": len(s["did_well"]), "tips": len(s["improve"])} for s in served["fluency_sections"]}
    assert event["payload"]["line_counts"] == counts
    assert event["payload"]["written_feedback_delivered"] == any(sum(row.values()) for row in counts.values())
    assert event["payload"]["written_feedback_delivered"] is written
    if not written:
        assert event["payload"]["written_feedback_reason"] == "card_check_failed"
