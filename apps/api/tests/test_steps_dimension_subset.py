"""A scoring unit that names a subset of the 4 steps dimensions (L760) scores only those dimensions.

The live score job judges, checkpoints and stores only the named dimensions. The record, the served report, its
receipt, the candidate debrief and the feedback chat bundle carry no overall score and no top tip. A unit that
names all 4 scores as a unit without the field. Synthetic data only, against the fake gateways of
test_steps_score_job.
"""

from __future__ import annotations

import json

import pytest
from aiw_scoring.engine_api import library_choice_for, unit_sha256

from app.repositories.runtime import session_repository
from app.schemas.score_protocols import STEPS_DIMENSIONS
from app.schemas.scoring_units import ScoringUnit
from app.services import feedback_chat
from app.services.job_errors import job_error_code
from app.services.steps_binding import unit_dimensions
from scripts.build_recovery_day_unit import recovery_day_unit
from steps_unit import compiled, demo_unit, envelope, reference, with_sha
from test_steps_score_job import _calls, _debrief, _served, steps
from test_steps_unit_session import _score

# Imported pytest fixture: listing it marks the import as used, so a test may take it as an argument.
__all__ = ["steps"]

ALL_FOUR = ["diligence", "description", "delegation", "discernment"]


def named(*dimensions):
    """The demo unit with a dimensions field."""
    return with_sha({**demo_unit(), "dimensions": list(dimensions)})


def library_named(*dimensions):
    """The Recovery Day unit as a library unit that chooses only the items and gates of the named dimensions.

    A unit that names fewer than 4 dimensions carries no item of another dimension, so it needs a library choice.
    """
    unit = recovery_day_unit("recovery_day_v1")
    data = json.loads(unit["files"][unit["rubric"]])
    data["library"] = library_choice_for(compiled(unit))
    data["library"]["items"] = {item: digest for item, digest in data["library"]["items"].items()
                                if any(item.startswith(name[:3]) for name in dimensions)}
    unit["files"][unit["rubric"]] = json.dumps(data)
    return with_sha({**unit, "version_label": "library_subset_v1", "dimensions": list(dimensions)})


def _first_attempt(pair):
    # A launch writes attempt_index into the policy; the fixture builds the session directly.
    session = session_repository.get_session(pair["t1"])
    session_repository.save_session(session.model_copy(update={"policy": {**session.policy, "attempt_index": 1}}))


def test_a_subset_unit_judges_and_stores_only_its_dimensions(steps):
    unit = library_named("description")
    pair = steps("ai_feedback", unit, reference(unit))
    score = _score(pair["t1"])
    record = score.session_record
    assert set(record.dimensions) == {"description"} and record.dimension_order == ["description"]
    assert set(score.dimension_scores) == {"description"}
    assert score.dimension_scores["description"] == record.dimensions["description"].level / 5
    assert score.overall_score is None
    calls = _calls(pair["t1"])
    assert {row.dimension for row in calls if row.purpose == "steps_judge"} == {"description"}
    assert {(row.dimension, row.stage) for row in calls if row.purpose == "steps_cards"} == {
        ("description", "initial"), ("review", "review"),
    }


def test_a_subset_report_has_one_card_no_overall_and_no_top_tip(steps):
    unit = library_named("description")
    pair = steps("ai_feedback", unit, reference(unit))
    level = _score(pair["t1"]).session_record.dimensions["description"].level
    payload, content = _served(pair["t1"])
    debrief = content["debrief"]
    assert [row["key"] for row in debrief["fluency_sections"]] == ["description"]
    assert debrief["fluency_sections"][0]["score_out_of_5"] == level
    assert debrief["overall_score"] is None and debrief["overall_score_out_of_5"] is None
    assert debrief["top_tip"] is None
    assert not any(line["is_top_tip"] for row in debrief["fluency_sections"] for line in row["improve"])
    assert "Overall" not in content["text"] and content["text"].startswith(f"Description: {level}")
    served = _debrief(pair["t1"])
    assert served.overall_score_out_of_5 is None and served.overall_score is None
    assert [row.key for row in served.fluency_sections] == ["description"]


def test_the_chat_bundle_of_a_subset_report_has_no_overall(steps):
    unit = library_named("description")
    pair = steps("ai_feedback_chat", unit, reference(unit))
    _first_attempt(pair)
    level = _score(pair["t1"]).session_record.dimensions["description"].level
    bundle = feedback_chat._session_record(pair["t1"], tenant_id="tenant_a", served=_served(pair["t1"]))["feedback_bundle"]
    assert bundle["scores"] == {"description": {"shown": level}}
    assert {move["move_id"][:3] for move in bundle["moves"]} <= {"des"}


def test_two_dimensions_without_protected_content_have_no_disclosure_tip(steps):
    unit = library_named("description", "diligence")
    pair = steps("ai_feedback_chat", unit, reference(unit))
    _first_attempt(pair)
    record = _score(pair["t1"]).session_record
    assert set(record.dimensions) == {"description", "diligence"}
    assert "dil_10" not in record.dimensions["diligence"].faults
    served = _served(pair["t1"])
    bundle = feedback_chat._session_record(pair["t1"], tenant_id="tenant_a", served=served)["feedback_bundle"]
    assert set(bundle["scores"]) == {"description", "diligence"}
    assert all(move["move_id"] != "dil_10" for move in bundle["moves"])
    assert all("must_not_share_with_ai" not in source for source in bundle["sources"])


def test_a_subset_task2_is_refused_before_any_call(steps):
    unit = library_named("description")
    pair = steps("ai_feedback", unit, reference(unit))
    _score(pair["t1"])
    with pytest.raises(ValueError) as raised:
        _score(pair["t2"])
    assert str(raised.value) == "steps_dimension_subset_task2"
    assert job_error_code(raised.value) == "steps_dimension_subset_task2"
    assert _calls(pair["t2"]) == []


def test_a_unit_that_names_all_four_scores_as_a_unit_without_the_field(steps):
    plain, four = demo_unit(), named(*ALL_FOUR)
    assert plain["unit_sha256"] == unit_sha256(ScoringUnit.model_validate(
        {key: value for key, value in plain.items() if key != "unit_sha256"}).model_dump(mode="json"))
    assert four["unit_sha256"] != plain["unit_sha256"]
    scores = [_score(steps("ai_feedback", unit, reference(unit))["t1"]) for unit in (plain, four)]
    records = [score.session_record for score in scores]
    assert records[0].dimensions == records[1].dimensions
    assert set(records[0].dimensions) == set(records[1].dimension_order) == STEPS_DIMENSIONS
    assert records[0].pins == records[1].pins and records[0].version_label == records[1].version_label
    assert scores[0].dimension_scores == scores[1].dimension_scores
    assert scores[0].overall_score == scores[1].overall_score is not None


def test_unit_dimensions_reads_the_unit_and_defaults_to_all_four():
    flow = {"scoring_binding": None}
    assert unit_dimensions(envelope(flow)) == STEPS_DIMENSIONS
    assert unit_dimensions(envelope(flow, scoring_unit=demo_unit())) == STEPS_DIMENSIONS
    assert unit_dimensions(envelope(flow, scoring_unit=named("diligence"))) == {"diligence"}
