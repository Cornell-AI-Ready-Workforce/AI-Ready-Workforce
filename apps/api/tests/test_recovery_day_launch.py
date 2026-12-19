"""A library revision can advance between a visitor's two tasks."""

from copy import deepcopy
from uuid import UUID, uuid4

from app.core.config import get_settings
from app.core.principal_context import PrincipalContext, with_principal
from app.repositories.runtime import scoring_repository, session_repository
from app.services.jobs import process_jobs_until_empty
from app.services.workers import touch_worker_heartbeat
from helpers import submit_self_assessment
from scenario_bundle_fixtures import SMOKE, acknowledge_preflight, bundle_library, imported, push
from scripts.aiw_ops import scenario_bundles
from scripts.build_recovery_day_unit import recovery_day_unit
from steps_unit import reference
from test_tryout_entries import shared

__all__ = ["bundle_library", "shared"]


def entry_link(client):
    result = client.post("/v1/assessment-open-entry", json={"visitor_id": str(uuid4()), "key": "recovery-day"})
    assert result.status_code == 201, result.text
    return result.json()["start_url"]


def complete_task(client, tenant, url, version, task):
    launched = client.post("/v1/assessment-launch", json={"token": url.split("token=", 1)[1]})
    assert launched.status_code == 201, launched.text
    launch = launched.json()
    sid = launch["session_id"]
    headers = {"Authorization": f"Bearer {launch['access_token']}", "X-AIW-Org-Slug": launch["organization_slug"]}
    if task == 1:
        acknowledge_preflight(client, sid, headers)
    touch_worker_heartbeat("tryout-worker")
    submitted = client.post(f"/v1/sessions/{sid}/submit", headers=headers, json={})
    assert submitted.status_code == 200, submitted.text
    process_jobs_until_empty()
    with with_principal(PrincipalContext(tenant_id=tenant, user_id="test", actor_type="operator")):
        session = session_repository.get_session(UUID(sid))
        assert session.instrument_snapshot["scoring_unit"]["version_label"] == version
        assert session.status == "scored"
        score = scoring_repository.get_report(UUID(sid)).score_result
        assert score.rubric_version == version
        items = score.session_record.dimensions["discernment"].item_statuses
        if version == "recovery_day_v3":
            assert set(items) == {"dis_1", "dis_2", "dis_3", "dis_4", "dis_12", "dis_14"}
        else:
            assert "dis_13" in items and "dis_14" not in items
    submit_self_assessment(client, sid, headers)
    base = f"/v1/assessment-sessions/{sid}"
    report = client.get(f"{base}/debrief", headers=headers)
    assert report.status_code == 200, report.text
    if task == 1:
        reflection = client.post(f"{base}/self-reflection", headers=headers,
                                 json={"did_well": "x" * 100, "improve_next": "y" * 100})
        assert reflection.status_code == 201, reflection.text
        reaction = client.post(f"{base}/feedback-reaction", headers=headers, json={"usefulness": "very"})
        assert reaction.status_code == 201, reaction.text
        return report.json()["next_attempt_start_url"]


def test_tryout_preserves_started_pair_and_upgrades_unused_link(client, operator_headers, shared, monkeypatch):
    monkeypatch.setattr(get_settings(), "git_sha", "3e601a4d0abc0123")
    monkeypatch.setattr(get_settings(), "model_provider", "smoke")
    current = scenario_bundles.read_folder(SMOKE.parent / "ai-fluency-recovery-day-v3")
    previous = deepcopy(current)
    previous["scoring"] = recovery_day_unit("recovery_day_v1")
    previous["manifest"]["flow_config"]["scoring_binding"] = reference(previous["scoring"])
    scenario = imported(client, operator_headers, previous, slug="recovery-day-v3")
    assigned = client.post("/v1/operator/tryout", headers=operator_headers,
                           json={"scenario_id": scenario, "feedback_condition": "ai_feedback_chat"})
    assert assigned.status_code == 200, assigned.text
    next_url = complete_task(client, shared, entry_link(client), "recovery_day_v1", 1)
    unused_url = entry_link(client)
    pushed = push(client, operator_headers, scenario, current)
    assert pushed.status_code == 200, pushed.text
    complete_task(client, shared, next_url, "recovery_day_v1", 2)
    fresh_url = complete_task(client, shared, unused_url, "recovery_day_v3", 1)
    complete_task(client, shared, fresh_url, "recovery_day_v3", 2)
