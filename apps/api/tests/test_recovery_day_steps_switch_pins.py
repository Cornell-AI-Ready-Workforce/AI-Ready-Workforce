"""The open-runs draft 13 switch one-shot holds the study1 pins that the shipped package computes."""

import json
import re

import pytest
from aiw_scoring.binding_resolution import shipped_pins
from aiw_scoring.engine_api import resolve_binding

from app.core.assessment_runs_common import ASSESSMENT_JOURNEY_TTL_HOURS
from app.events.registry import resolve_producer
from app.schemas.task_families import TaskFamilyFlowConfig


from tests.recovery_day_sql_scope import SYNTHETIC_ONE_SHOTS

SWITCH = SYNTHETIC_ONE_SHOTS / "recovery-day-steps-switch.sql"


def _binding_literal() -> dict[str, str]:
    found = re.findall(r"target_binding CONSTANT jsonb := '([^']*)';", SWITCH.read_text())
    assert len(found) == 1
    return json.loads(found[0])


def test_switch_pins_equal_the_shipped_study1_pins():
    literal = _binding_literal()
    assert literal == shipped_pins("study1")
    resolved = resolve_binding(
        literal["id"], binding_sha256=literal["binding_sha256"], facts_sha256=literal["facts_sha256"]
    )
    assert resolved.binding_id == "study1"


def test_switched_flow_config_validates():
    flow = TaskFamilyFlowConfig.model_validate({"scoring_protocol": "steps_v1", "scoring_binding": _binding_literal()})
    assert flow.model_dump(mode="json")["scoring_binding"] == shipped_pins("study1")


def test_guard_c_and_d_windows_equal_the_journey_ttl():
    # L542: guard c uses the guard d window.
    assert re.findall(r"interval '(\d+) hours'", SWITCH.read_text()) == [str(ASSESSMENT_JOURNEY_TTL_HOURS)] * 2


def test_guard_c_reads_candidate_events():
    assert "e.actor = 'candidate'" in SWITCH.read_text()


@pytest.mark.parametrize(
    "producer", ["session_ingest", "candidate_workspace", "deliverables", "oral_responses", "assistant_feedback"]
)
def test_candidate_activity_producers_write_the_candidate_actor(producer):
    # Guard c reads candidate activity through event_logs.actor = 'candidate'.
    assert resolve_producer(producer).actor.value == "candidate"
