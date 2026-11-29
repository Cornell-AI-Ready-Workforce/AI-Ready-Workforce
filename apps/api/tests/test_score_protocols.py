from types import SimpleNamespace

import pytest
from pydantic import TypeAdapter, ValidationError

from app.schemas.contracts import AssessmentDebrief, ScoreResult, SelfReflectionStatus
from app.schemas.score_protocols import (
    STEPS_CONFIDENCE,
    STEPS_NEEDS_HUMAN_REVIEW,
    ScoreRunMode,
    ScoringProtocolRetiredError,
    StepsSessionRecord,
    refuse_retired_protocol,
    stored_scoring_protocol,
)
from app.schemas.task_families import TaskFamilyFlowConfig
from app.services import jobs, score_job_setup
from app.services.job_errors import job_error_code, job_error_detail
from app.services.retired_score_guard import refuse_retired_snapshot
from app.services.scoring import assert_evaluator_conformance
from retired_rows import LEGACY, MOVES, UNKNOWN

SHA = "a" * 64
ENGINE_SHA = "3e601a4d0"
BINDING = {"id": "study1", "binding_sha256": "b" * 64, "facts_sha256": "c" * 64}
LEVELS = {"description": 3, "delegation": 4, "discernment": 2, "diligence": 5}
# level / 5 per dimension, and the mean level (3.5) / 5.
SCORES = {"description": 0.6, "delegation": 0.8, "discernment": 0.4, "diligence": 1.0}
OVERALL = 0.7


def dimension(**changes):
    return {
        "level": 3,
        "lower_bound": False,
        "yes": 4,
        "medium_or_hard": 2,
        "hard": 1,
        "item_statuses": {"des_1": "yes", "des_2": "cannot_assess", "des_3": "not_assessed"},
        "faults": {"des_9": False, "des_10": "cannot_assess", "des_11": "not_assessed"},
        "cannot_assess": [{"item": "des_2", "reason": "absent_record"}],
        **changes,
    }


def record(**changes):
    order = ["delegation", "description", "diligence", "discernment"]
    return {
        "version_label": "recovery_day_v1",
        "order_rule": "hash",
        "dimension_order": order,
        "packet_sha256": SHA,
        "entry_sha256": SHA,
        "pins": {
            "rubric_sha256": SHA,
            "prompt_sha256": SHA,
            "levels_table_sha256": SHA,
            "binding_sha256": SHA,
            "tier_source_sha256": SHA,
            "facts_sha256": SHA,
            "engine_sha": ENGINE_SHA,
            "model_route": "nto.gemini-4-argon",
            "reasoning_effort": "high",
        },
        "dimensions": {name: dimension(level=LEVELS[name]) for name in order},
        **changes,
    }


def steps_result(**changes):
    return {
        "scoring_protocol": "steps_v1",
        "session_record": record(),
        "session_id": "00000000-0000-4000-8000-000000000001",
        "objective_metrics": {},
        "dimension_scores": SCORES,
        "overall_score": OVERALL,
        "confidence": STEPS_CONFIDENCE,
        "needs_human_review": STEPS_NEEDS_HUMAN_REVIEW,
        "scorer_version": ENGINE_SHA,
        **changes,
    }


@pytest.mark.parametrize(
    "annotation",
    [
        AssessmentDebrief.model_fields["scoring_protocol"].annotation,
        SelfReflectionStatus.model_fields["scoring_protocol"].annotation,
    ],
)
def test_a_served_protocol_field_accepts_only_steps_v1(annotation):
    # ScoreResult and TaskFamilyFlowConfig read a stored value as str (test_retired_scoring_protocols).
    adapter = TypeAdapter(annotation)
    assert adapter.validate_python("steps_v1") == "steps_v1"
    with pytest.raises(ValidationError):
        adapter.validate_python("steps_v2")


def test_lab_import_is_a_run_mode():
    assert TypeAdapter(ScoreRunMode).validate_python("lab_import") == "lab_import"


def test_steps_result_round_trips_its_record_through_json():
    result = ScoreResult.model_validate(steps_result())
    stored = result.model_dump(mode="json")
    assert stored["session_record"] == {**record(), "lab_run_id": None}
    assert (stored["dimension_scores"], stored["overall_score"]) == (SCORES, OVERALL)
    assert isinstance(ScoreResult.model_validate(stored).session_record, StepsSessionRecord)


@pytest.mark.parametrize(
    "change",
    [
        {"dimensions": {name: dimension() for name in ("delegation", "description", "diligence")}},
        {"dimension_order": ["delegation", "delegation", "diligence", "discernment"]},
        {"dimension_order": ["delegation", "description", "diligence"]},
        {"version_label": "draft_12"},
        {"version_label": "Generator_smoke_v1"},
        {"version_label": "generator_smoke_v0"},
        {"version_label": "u" * 30 + "_v1"},
        {"order_rule": "random"},
        {"packet_sha256": "A" * 64},
        {"confidence": 0.9},
        {"certainty": "high"},
        {"pins": {**record()["pins"], "engine_sha": "a" * 40}},
        {"pins": {**record()["pins"], "facts_sha256": None}},
        {"lab_run_id": ""},
    ],
)
def test_steps_record_refuses_a_wrong_record(change):
    with pytest.raises(ValidationError):
        StepsSessionRecord.model_validate(record(**change))


@pytest.mark.parametrize("label", ["generator_smoke_v1", "unit_demo_v12", "u" * 29 + "_v1"])
def test_steps_record_takes_the_label_of_its_scoring_unit(label):
    assert StepsSessionRecord.model_validate(record(version_label=label)).version_label == label


def test_steps_record_keeps_its_lab_run_id():
    assert StepsSessionRecord.model_validate(record(lab_run_id="lab-run-1")).lab_run_id == "lab-run-1"


@pytest.mark.parametrize(
    "change",
    [
        {"level": 0},
        {"level": 6},
        {"level": True},
        {"level": 3.0},
        {"lower_bound": "false"},
        {"yes": -1},
        {"hard": 3, "medium_or_hard": 2},
        {"medium_or_hard": 5},
        {"item_statuses": {"des_1": "maybe"}},
        {"faults": {"des_9": 1}},
        {"cannot_assess": [{"item": "des_2", "reason": "absent_record", "note": "participant text"}]},
        {"confidence": 0.5},
    ],
)
def test_steps_record_refuses_a_wrong_dimension(change):
    dimensions = {**record()["dimensions"], "diligence": dimension(**change)}
    with pytest.raises(ValidationError):
        StepsSessionRecord.model_validate(record(dimensions=dimensions))


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"session_record": None}, "steps_score_record_required"),
        ({"scorer_version": "0.36.0"}, "steps_score_record_required"),
        ({"confidence": 0.8}, "steps_score_record_required"),
        ({"needs_human_review": True}, "steps_score_record_required"),
        ({"dimension_scores": {}}, "steps_score_record_mismatch"),
        ({"dimension_scores": {**SCORES, "diligence": 0.8}}, "steps_score_record_mismatch"),
        ({"dimension_scores": {**SCORES, "deliver": 0.7}}, "steps_score_record_mismatch"),
        ({"overall_score": None}, "steps_score_record_mismatch"),
        ({"overall_score": 0.75}, "steps_score_record_mismatch"),
    ],
)
def test_score_result_refuses_a_record_that_does_not_match_its_protocol(change, code):
    with pytest.raises(ValidationError, match=code):
        ScoreResult.model_validate(steps_result(**change))


@pytest.mark.parametrize("protocol", [LEGACY, MOVES, UNKNOWN])
def test_score_result_refuses_a_retired_protocol(protocol):
    with pytest.raises(ScoringProtocolRetiredError, match=f"^scoring_protocol_retired:{protocol}$"):
        ScoreResult.model_validate(steps_result(scoring_protocol=protocol))


NO_VALUE = [{}, {"scoring_protocol": None}, {"scoring_protocol": ""}]
NO_VALUE_IDS = ["missing_key", "json_null", "empty_string"]


@pytest.mark.parametrize(("flow", "token"), list(zip(NO_VALUE, ["unset", "unset", ""])), ids=NO_VALUE_IDS)
def test_a_snapshot_without_a_protocol_is_unset_and_an_empty_one_prints_itself(flow, token):
    with pytest.raises(ScoringProtocolRetiredError, match=f"^scoring_protocol_retired:{token}$"):
        refuse_retired_snapshot({"flow_config": flow})


@pytest.mark.parametrize("dump", NO_VALUE, ids=NO_VALUE_IDS)
def test_a_stored_score_dump_without_a_protocol_value_reads_as_unset(dump):
    # A stored dump read a null or empty value as the missing-key value before this change too.
    with pytest.raises(ScoringProtocolRetiredError, match="^scoring_protocol_retired:unset$"):
        refuse_retired_protocol(stored_scoring_protocol(dump))


def test_steps_v1_flow_config_dumps_its_binding():
    # Publication and activation require the binding (test_retired_scoring_protocols).
    config = TaskFamilyFlowConfig(scoring_protocol="steps_v1", scoring_binding=BINDING)
    assert config.model_dump(mode="json")["scoring_binding"] == BINDING


@pytest.mark.parametrize(
    "binding",
    [
        {**BINDING, "id": ""},
        {**BINDING, "binding_sha256": "B" * 64},
        {**BINDING, "facts_sha256": "c" * 63},
        {key: value for key, value in BINDING.items() if key != "facts_sha256"},
        {**BINDING, "rubric_sha256": SHA},
    ],
)
def test_steps_v1_flow_config_refuses_a_wrong_binding_shape(binding):
    with pytest.raises(ValidationError):
        TaskFamilyFlowConfig(scoring_protocol="steps_v1", scoring_binding=binding)


@pytest.mark.parametrize("protocol", [LEGACY, MOVES, UNKNOWN])
def test_other_protocols_refuse_a_binding_and_keep_their_dump(protocol):
    with pytest.raises(ValidationError, match="flow_config_scoring_binding_unexpected"):
        TaskFamilyFlowConfig(scoring_protocol=protocol, scoring_binding=BINDING)
    assert "scoring_binding" not in TaskFamilyFlowConfig(scoring_protocol=protocol).model_dump(mode="json")


def test_steps_result_skips_legacy_conformance_checks():
    # The legacy check would refuse dimension scores that have no dimension evidence.
    assert_evaluator_conformance(ScoreResult.model_validate(steps_result()))


@pytest.mark.parametrize(
    ("field", "value"),
    [("dimension_scores", {**SCORES, "description": 0.8}), ("dimension_scores", {}), ("overall_score", 0.6)],
)
def test_conformance_pins_the_steps_scores_again(field, value):
    result = ScoreResult.model_validate(steps_result())
    setattr(result, field, value)
    with pytest.raises(ValueError, match="steps_score_record_mismatch"):
        assert_evaluator_conformance(result)


@pytest.mark.parametrize(
    ("mode", "is_preview", "git_sha", "code"),
    [
        ("fixture", False, "3e601a4d0abc", "steps_v1_fixture_mode_unsupported"),
        ("replay", False, "3e601a4d0abc", "steps_v1_replay_mode_unsupported"),
        ("rescore", False, "3e601a4d0abc", "steps_v1_rescore_mode_unsupported"),
        ("live", False, "", "steps_engine_sha_missing"),
        ("live", False, "unknown", "steps_engine_sha_missing"),
    ],
)
def test_score_job_refuses_a_steps_v1_session_it_cannot_score(monkeypatch, mode, is_preview, git_sha, code):
    session = SimpleNamespace(
        instrument_snapshot={"flow_config": {"scoring_protocol": "steps_v1"}}, is_preview=is_preview
    )
    monkeypatch.setattr(score_job_setup.session_repository, "get_session", lambda _session_id: session)
    monkeypatch.setattr("app.services.steps_scoring.get_settings", lambda: SimpleNamespace(git_sha=git_sha))
    job = SimpleNamespace(request_payload={"session_id": "00000000-0000-4000-8000-000000000001", "mode": mode})
    with pytest.raises(ValueError, match=code) as raised:
        score_job_setup.prepare_score_job(job)
    assert job_error_code(raised.value) == code
    # A ValueError classifies as validation_error, so the score job fails permanently and does not retry.
    error_code = jobs._classify_error(raised.value)
    assert error_code == "validation_error"
    assert jobs._is_permanent_job_error("score", error_code, job_error_detail(raised.value)) is True


@pytest.mark.parametrize(
    "code",
    [
        "steps_score_record_required",
        "steps_judge_failed",
        "steps_smoke_schema_unsupported",
        "steps_smoke_candidates_invalid",
        "steps_task1_report_missing",
        "steps_task1_revision_purged",
        "steps_task1_cards_missing",
        "steps_feedback_not_served",
        "steps_score_record_mismatch",
        "steps_wording_invalid",
        "steps_wording_engine_override",
        "scoring_binding_missing",
        "scoring_binding_unknown",
        "scoring_binding_sha256_mismatch",
        "scoring_binding_facts_sha256_mismatch",
        "scoring_unit_invalid",
        "session_instrument_snapshot_integrity_mismatch",
        "scoring_binding_reference_mismatch",
        "scoring_version_label_invalid",
        "steps_wording_missing",
        "provider_litellm_auth_failed",
        "provider_litellm_route_mismatch",
        "provider_smoke_production_refused",
    ],
)
def test_steps_job_error_codes_are_kept(code):
    error = RuntimeError(f"{code}: detail")
    assert job_error_code(error) == code
    assert job_error_detail(error).split(";")[0] == code
