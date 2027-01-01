"""Frozen units survive debrief, chat reads and score-job retry unchanged."""

import json
from copy import deepcopy
from pathlib import Path

import pytest
import test_steps_score_job
from aiw_scoring.engine_api import library_choice_for, unit_pins
from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel
from app.models.judge_checkpoints import StepsJudgeCheckpointModel as Checkpoint
from app.repositories.runtime import scoring_repository, session_repository
from app.services import feedback_chat, score_job, score_job_evaluation, steps_binding, steps_scoring
from scripts.build_recovery_day_unit import recovery_day_unit
from sqlalchemy import select
from steps_unit import compiled, reference, with_sha
from test_score_results_columns import running_job
from test_steps_score_job import _calls, _debrief, _served, steps  # noqa: F401
from test_steps_score_job_attempts import _set_attempt

FIXTURES = Path(__file__).resolve().parents[3] / "packages/aiw-scoring/tests/fixtures"


def acme_unit():
    root = FIXTURES / "library_acme_ferry"
    return with_sha(dict(
        version_label="acme_ferry_v1", rubric="scenario/acme_ferry-rubric.json",
        binding="scenario/acme_ferry-binding.json",
        files={str(path.relative_to(root)): path.read_text() for path in root.rglob("*.json")},
    ))


def score_rows(sid):
    with SessionLocal() as db:
        rows = db.scalars(select(ScoreResultModel).where(
            ScoreResultModel.session_id == str(sid)).order_by(ScoreResultModel.id)).all()
        data = [{column.name: getattr(row, column.name) for column in row.__table__.columns}
                for row in rows]
        return json.dumps(data, sort_keys=True, separators=(",", ":"), default=str).encode()


def frozen_job(make_steps, monkeypatch, scenario):
    unit = with_sha(recovery_day_unit("recovery_day_v1")) if scenario == "rd_bundle" else acme_unit()
    resolved = compiled(unit)
    fixture = "rd" if scenario == "rd_bundle" else scenario
    expected = json.loads((FIXTURES / f"library_{fixture}_requests.json").read_bytes())["unit_pins"]
    assert unit_pins(resolved) == expected
    if scenario == "acme_ferry":
        titles = {row["title"].removeprefix("sources/") for facts in resolved.facts.values()
                  for row in facts["sources"]}
        monkeypatch.setattr(test_steps_score_job, "SOURCES", tuple(sorted(titles)))
    pair = make_steps("ai_feedback_chat", unit, reference(unit))
    sid = pair["t1"]
    session = session_repository.get_session(sid)
    policy = deepcopy(session.policy)
    if scenario == "acme_ferry":
        brief = policy["cowork_brief"]
        brief["deliverables"].append(dict(brief["deliverables"][0], key="rider_notice"))
    policy["attempt_index"] = 1
    session = session.model_copy(update={"policy": policy})
    session_repository.save_session(session)
    return session, running_job(session), expected


@pytest.mark.parametrize("scenario", ["rd_bundle", "acme_ferry"])
def test_frozen_unit_debrief_chat_and_retry_keep_score_rows(steps, monkeypatch, scenario):  # noqa: F811
    session, job, expected = frozen_job(steps, monkeypatch, scenario)
    sid = session.id
    frozen = deepcopy(session.instrument_snapshot)
    score_job._handle_score_session(job)
    before = score_rows(sid)
    assert json.loads(before)
    assert _debrief(sid).scoring_protocol == "steps_v1"
    served = _served(sid)
    calls = _calls(sid)
    assert len(calls) == 9  # Four judges, four writers and one review.
    assert sum(row.stage == "review" for row in calls) == 1
    monkeypatch.setattr(steps_binding, "_UNITS", {})
    record = feedback_chat._session_record(sid, tenant_id="tenant_a", served=served)
    assert record["feedback_bundle"]["moves"]
    assert unit_pins(steps_binding.resolve_session_binding(frozen)) == expected
    score_job._handle_score_session(job)
    assert score_rows(sid) == before
    assert {row.id for row in _calls(sid)} == {row.id for row in calls}
    assert _served(sid) == served
    assert session_repository.get_session(sid).instrument_snapshot == frozen


def comparable_score_rows(sid):
    rows = json.loads(score_rows(sid))
    for row in rows:
        for field in ("id", "session_id", "score_run_id", "scored_at"):
            row.pop(field, None)
        # These receipts contain the sessions' different artifact/revision UUIDs.
        for field in ("packet_sha256", "entry_sha256"):
            row["session_record"].pop(field, None)
    return rows


@pytest.mark.parametrize("scenario", ["rd_bundle", "acme_ferry"])
def test_unfinished_frozen_unit_retries_from_judge_checkpoints(steps, monkeypatch, scenario):  # noqa: F811
    baseline, baseline_job, _ = frozen_job(steps, monkeypatch, scenario)
    score_job._handle_score_session(baseline_job)
    expected = comparable_score_rows(baseline.id)
    # Session IDs choose the permutation; hold it equal for the two independent runs.
    order = expected[0]["session_record"]["dimension_order"]
    monkeypatch.setattr(steps_scoring, "session_dimension_order", lambda _sid: list(order))
    session, job, pins = frozen_job(steps, monkeypatch, scenario)
    real = score_job_evaluation.persist_score_report

    def failed_write(*args, **kwargs):
        raise RuntimeError("probe_score_write_failed")

    monkeypatch.setattr(score_job_evaluation, "persist_score_report", failed_write)
    with pytest.raises(RuntimeError, match="^probe_score_write_failed$"):
        score_job._handle_score_session(job)
    assert score_rows(session.id) == b"[]"
    assert _served(session.id) is None
    assert session_repository.get_session(session.id).status == "submitted"
    with SessionLocal() as db:
        assert {row.dimension for row in db.scalars(select(Checkpoint).where(
            Checkpoint.job_id == job.id))} == {"description", "delegation", "discernment", "diligence"}
    judges = [row.id for row in _calls(session.id) if row.purpose == "steps_judge"]
    assert len(judges) == 4
    monkeypatch.setattr(score_job_evaluation, "persist_score_report", real)
    monkeypatch.setattr(steps_binding, "_UNITS", {})
    score_job._handle_score_session(_set_attempt(job.id, 2))
    assert {row.id for row in _calls(session.id) if row.purpose == "steps_judge"} == set(judges)
    assert comparable_score_rows(session.id) == expected
    assert unit_pins(steps_binding.resolve_session_binding(session.instrument_snapshot)) == pins


def test_library_score_job_omits_a_removed_item_and_serves_its_report(steps):  # noqa: F811
    unit = recovery_day_unit("recovery_day_v1")
    data = json.loads(unit["files"][unit["rubric"]])
    data["library"] = library_choice_for(compiled(unit))
    data["library"]["items"].pop("des_3")
    unit["files"][unit["rubric"]] = json.dumps(data)
    unit["version_label"] = "library_score_v1"
    unit = with_sha(unit)
    requests = []
    answer = steps.answers["steps_judge"]

    def capture(body):
        requests.append(json.loads(body))
        return answer(body)

    steps.answers["steps_judge"] = capture
    pair = steps("ai_feedback_chat", unit, reference(unit))
    sid = pair["t1"]
    score_job._handle_score_session(running_job(session_repository.get_session(sid)))
    assert session_repository.get_session(sid).status == "scored"
    report = scoring_repository.get_report(sid)
    assert report is not None and report.score_result.rubric_version == unit["version_label"]
    statuses = report.score_result.session_record.dimensions["description"].item_statuses
    assert "des_3" not in statuses and "des_11" in statuses
    assert _served(sid) is not None
    assert len(requests) == 4
    request = next(row for row in requests
                   if row["response_format"]["json_schema"]["name"] == "description_steps")
    assert "des_new_content" not in request["messages"][0]["content"]
    schema = request["response_format"]["json_schema"]["schema"]
    assert "des_new_content" not in schema["properties"]
    assert "des_3" not in schema["properties"]["cannot_assess_items"]["items"]["properties"]["item"]["enum"]
