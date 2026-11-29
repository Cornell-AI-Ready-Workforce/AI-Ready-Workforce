"""Promoted CSV bonus cells use original moves shown values, while level cells stay current."""

import csv
import io
from uuid import UUID

import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.assessments import AssessmentRunModel
from app.models.entities import ScoreResultModel
from app.services.assessment_runs import assessment_run_export_csv
from app.services.recovery_day_v3 import recovery_day_v3_pins
from retired_rows import MOVES, freeze_retired_protocol
from test_score_protocols import dimension
from test_score_switch import switch
from test_score_version_import import TENANT, bundle, entry, post, registered_tenant  # noqa: F401
from test_score_version_serving import served_pair

KEYS = ("delegation", "description", "discernment", "diligence")
OVERALL_CELLS = ("task1_overall_shown", "task2_overall_shown", "task1_overall_5dim", "task2_overall_5dim")


def record(shown):
    return {"scores": {"overall": {"shown": shown}}}


def bonus_pair(client, operator_headers, monkeypatch, *, records, levels=(5, 1)):
    first, second, run_id = served_pair(monkeypatch)
    for session in (first, second):
        freeze_retired_protocol(session.id, protocol=MOVES)
    with SessionLocal.begin() as db:
        db.get(AssessmentRunModel, run_id).attempt_keys = ["task1", "task2"]
        for session, raw in zip((first, second), records, strict=True):
            original = db.scalar(select(ScoreResultModel).where(ScoreResultModel.session_id == str(session.id)))
            original.session_record = raw
    entries = [entry(session.id, task=task, dimensions={key: dimension(level=level) for key in KEYS})
               for task, session, level in zip((1, 2), (first, second), levels, strict=True)]
    chunk = bundle(entries, [str(first.task_family_id)], version_label="recovery_day_v3")
    chunk["pins"] |= recovery_day_v3_pins()
    response = post(client, operator_headers, chunk)
    assert response.status_code == 200, response.text
    return first, second, run_id, chunk


def cells(run_id):
    return list(csv.DictReader(io.StringIO(assessment_run_export_csv(run_id=UUID(run_id), tenant_id=TENANT))))


def assert_cells(rows, expected):
    assert len(rows) == 2
    assert {row["bonus_status"] for row in rows} == {expected}
    assert all(row[key] == "" for row in rows for key in OVERALL_CELLS)


@pytest.mark.parametrize("shown,levels,expected", [
    ((2, 4), (5, 1), "improved"),
    ((4, 2), (1, 5), "not_improved"),
    ((5, 5), (5, 1), "improved"),
    ((3, 3), (1, 5), "not_improved"),
])
def test_fully_promoted_bonus_uses_original_shown_values(client, operator_headers, monkeypatch, shown, levels, expected):
    _, _, run_id, chunk = bonus_pair(client, operator_headers, monkeypatch,
                                    records=tuple(record(value) for value in shown), levels=levels)
    response = switch(client, operator_headers, chunk)
    assert response.status_code == 200, response.text
    rows = cells(run_id)
    assert_cells(rows, expected)
    assert {(row["task1_discernment_level"], row["task2_discernment_level"]) for row in rows} == {
        (str(levels[0]), str(levels[1]))}


@pytest.mark.parametrize("task,raw", [
    (1, None),
    (1, {}),
    (1, {"scores": []}),
    (1, {"scores": {"overall": []}}),
    (1, record(None)),
    (1, record(True)),
    (1, record(0)),
    (1, record(6)),
    (1, record("3")),
    (1, record(3.0)),
    (2, {}),
])
def test_invalid_original_shown_is_incomplete_without_a_level_fallback(client, operator_headers, monkeypatch, task, raw):
    records = [record(2), record(4)]
    records[task - 1] = raw
    _, _, run_id, chunk = bonus_pair(client, operator_headers, monkeypatch, records=records)
    assert switch(client, operator_headers, chunk).status_code == 200
    assert_cells(cells(run_id), f"incomplete_task{task}")


@pytest.mark.parametrize("promoted_task", [1, 2])
def test_mixed_group_keeps_the_retired_status(client, operator_headers, monkeypatch, promoted_task):
    _, _, run_id, chunk = bonus_pair(client, operator_headers, monkeypatch, records=(record(2), record(4)))
    chunk = {**chunk, "sessions": [chunk["sessions"][promoted_task - 1]]}
    assert switch(client, operator_headers, chunk).status_code == 200
    assert_cells(cells(run_id), "scoring_protocol_retired")


def test_unpromoted_retired_group_keeps_the_retired_status(client, operator_headers, monkeypatch):
    _, _, run_id, _ = bonus_pair(client, operator_headers, monkeypatch, records=(record(2), record(4)))
    assert_cells(cells(run_id), "scoring_protocol_retired")


def test_reverse_returns_the_original_bonus_cell_to_retired(client, operator_headers, monkeypatch):
    _, _, run_id, chunk = bonus_pair(client, operator_headers, monkeypatch, records=(record(2), record(4)))
    assert switch(client, operator_headers, chunk).status_code == 200
    assert_cells(cells(run_id), "improved")
    assert switch(client, operator_headers, chunk, reverse=True).status_code == 200
    assert_cells(cells(run_id), "scoring_protocol_retired")
