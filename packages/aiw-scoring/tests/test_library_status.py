"""Core usage records and strict two-scenario promotion for new library entries."""

import pytest

from aiw_scoring.library import check_status, load_entries
from aiw_scoring.rubric import RubricError


def record(scenario):
    return dict(scenario=scenario, unit_label=f"{scenario}_v1", lock="L409")


@pytest.mark.parametrize("scenarios,passes", [
    (["a"], [record("a")]),
    (["a", "b"], [record("a")]),
])
def test_library_status_refuses_missing_second_scenario_or_pass(scenarios, passes):
    entry = dict(id="probe", status="library", scenarios=scenarios, passes=passes)
    with pytest.raises(RubricError, match="library_status_requires_two_scenario_passes:probe"):
        check_status(entry)


def test_library_status_accepts_two_scenario_passes():
    check_status(dict(id="probe", status="library", scenarios=["a", "b"],
                      passes=[record("a"), record("b")]))


@pytest.mark.parametrize("status", ["core", "library"])
def test_duplicate_scenarios_are_refused_before_promotion(status):
    with pytest.raises(RubricError, match="library_scenarios_passes_mismatch:probe"):
        check_status(dict(id="probe", status=status, scenarios=["a", "a"], passes=[record("a")]))


# Non-library statuses all bypass the same promotion-only condition.
@pytest.mark.parametrize("status", ["core", "held"])
def test_unpromoted_or_core_entry_needs_no_second_scenario(status):
    check_status(dict(id="probe", status=status, scenarios=["a"], passes=[record("a")]))


def test_unknown_status_is_refused():
    with pytest.raises(RubricError, match="^library_status_invalid:probe$"):
        check_status(dict(id="probe", status="unknown", scenarios=["a"], passes=[record("a")]))


@pytest.mark.parametrize("passes", [
    [{"scenario": "a", "unit_label": "a_v1"}],
    [{"scenario": "a", "unit_label": "", "lock": "L409"}],
    [{"scenario": "a", "unit_label": "a_v1", "lock": ""}],
])
def test_pass_requires_live_unit_and_owner_lock(passes):
    with pytest.raises(RubricError, match="library_pass_invalid:probe"):
        check_status(dict(id="probe", status="library", scenarios=["a", "b"], passes=passes))


@pytest.mark.parametrize("scenarios,passes", [
    (["a"], []),
    ([], [record("a")]),
    (["a"], [record("b")]),
])
def test_scenarios_equal_pass_usage_for_core_too(scenarios, passes):
    with pytest.raises(RubricError, match="library_scenarios_passes_mismatch:probe"):
        check_status(dict(id="probe", status="core", scenarios=scenarios, passes=passes))


def test_shipped_entry_statuses_have_valid_usage_records():
    for entry in load_entries().values():
        assert entry["status"] == ("held" if entry["id"] == "del_5" else "core")
        assert "pass_records" not in entry
        check_status(entry)
