"""Research export 1.8: served flag, run mode and the steps_v1 score record (synthetic data only).

From 1.10 a retired (legacy, moves_v1) row exports its ids and provenance with null score fields (L539).
"""

from __future__ import annotations

import json
import logging
import re
from types import SimpleNamespace
from uuid import uuid4

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401

from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel, ScoreRunModel
from retired_rows import LEGACY, MOVES
from test_score_protocols import ENGINE_SHA, record
from test_ws19_research_exports import _archive, _jsonl, _seed_attempt_pair

pytestmark = pytest.mark.usefixtures("research_export_storage")

STEPS_RECORD_KEYS = [
    "version_label",
    "order_rule",
    "dimension_order",
    "packet_sha256",
    "entry_sha256",
    "pins",
    "dimensions",
    "lab_run_id",
]
PIN_KEYS = {
    "rubric_sha256",
    "prompt_sha256",
    "levels_table_sha256",
    "binding_sha256",
    "tier_source_sha256",
    "facts_sha256",
    "engine_sha",
    "model_route",
    "reasoning_effort",
}
DIMENSION_KEYS = {"level", "lower_bound", "yes", "medium_or_hard", "hard", "item_statuses", "faults", "cannot_assess"}


def _score_row(*, session_id, run_id, protocol, session_record, scorer_version, **values):
    return ScoreResultModel(
        id=str(uuid4()),
        tenant_id="tenant_a",
        session_id=session_id,
        score_run_id=run_id,
        scoring_protocol=protocol,
        session_record=session_record,
        scorer_version=scorer_version,
        objective_metrics=values.get("objective_metrics", {}),
        overall_score=0.6,
        dimension_scores={"delegation": 0.6, "description": 0.6, "discernment": 0.6, "diligence": 0.6},
        confidence=0.0,
        needs_human_review=False,
        rubric_version="recovery_day_v1",
        task_family_version="1",
        model_id="synthetic-model",
        llm_traces=[],
        dimension_evidence={},
        trigger_codes=[],
        trigger_impacts=[],
    )


def _seed_versions(client, admin_headers, *, steps_record, moves_record):
    """A served moves_v1 row and an imported recovery_day_v1 version row for one session.

    The other session's row belongs to a current rescore run that is still running.
    """
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    session_id, served_run, version_run, running_run = session_ids[0], str(uuid4()), str(uuid4()), str(uuid4())
    with SessionLocal.begin() as db:
        db.add(
            ScoreRunModel(
                id=running_run,
                tenant_id="tenant_a",
                session_id=session_ids[1],
                scorer_version="1.0.0",
                rubric_record_id="rubric-1",
                rubric_version="1",
                status="running",
                is_current=True,
                mode="rescore",
            )
        )
        db.add(
            ScoreRunModel(
                id=served_run,
                tenant_id="tenant_a",
                session_id=session_id,
                scorer_version="1.0.0",
                rubric_record_id="rubric-1",
                rubric_version="1",
                status="completed",
                is_current=True,
                mode="live",
            )
        )
        db.add(
            ScoreRunModel(
                id=version_run,
                tenant_id="tenant_a",
                session_id=session_id,
                scorer_version=ENGINE_SHA,
                rubric_record_id="rubric-1",
                rubric_version="recovery_day_v1",
                status="completed",
                is_current=False,
                mode="lab_import",
            )
        )
        db.flush()
        db.add(
            _score_row(
                session_id=session_id,
                run_id=served_run,
                protocol=MOVES,
                session_record=moves_record,
                scorer_version="1.0.0",
            )
        )
        db.add(
            _score_row(
                session_id=session_id,
                run_id=version_run,
                protocol="steps_v1",
                session_record=steps_record,
                scorer_version=ENGINE_SHA,
                objective_metrics={"checks": 2, "modelConfidence": 0.7},
            )
        )
        db.add(
            _score_row(
                session_id=session_ids[1],
                run_id=running_run,
                protocol=LEGACY,
                session_record=None,
                scorer_version="1.0.0",
            )
        )
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/derived", headers=admin_headers)
    assert response.status_code == 200, response.text
    return session_id, served_run, version_run, response


def _hidden(key: str) -> bool:
    # Any key that contains "confidence"; "certainty" as a whole word ("uncertainty_handling" is a dimension).
    words = re.split(r"[^a-z0-9]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key).lower())
    return "confidence" in "".join(words) or "certainty" in words


def _hidden_keys(value, path="") -> list[str]:
    if isinstance(value, dict):
        return [
            found
            for key, item in value.items()
            for found in ([f"{path}.{key}"] if _hidden(key) else []) + _hidden_keys(item, f"{path}.{key}")
        ]
    if isinstance(value, list):
        return [found for index, item in enumerate(value) for found in _hidden_keys(item, f"{path}[{index}]")]
    return []


def test_served_moves_row_and_imported_version_row_both_export_with_one_served(client, admin_headers):
    steps = record(lab_run_id="lab-run-1")
    session_id, served_run, version_run, response = _seed_versions(
        client,
        admin_headers,
        steps_record=steps,
        moves_record={"scorer_version": "1.0.0"},
    )
    with _archive(response) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        columns = json.loads(archive.read("schema/records.json"))["scores"]["columns"]
        scores = _jsonl(archive, "records/scores.jsonl")
    assert manifest["export_schema_version"] == "1.11"
    assert (columns["served"], columns["run_mode"]) == ("BOOLEAN", "VARCHAR(16)")
    assert len(scores) == 3 and all(row.keys() == columns.keys() for row in scores)
    running = next(row for row in scores if row["session_id"] != session_id)
    assert (running["served"], running["run_mode"]) == (False, "rescore")
    assert (running["scoring_protocol"], running["score_status"]) == (LEGACY, "scoring_protocol_retired")
    rows = {row["score_run_id"]: row for row in scores if row["session_id"] == session_id}
    assert rows.keys() == {served_run, version_run}
    assert [row["served"] for row in rows.values()].count(True) == 1
    served, version = rows[served_run], rows[version_run]
    assert (served["served"], served["run_mode"], served["scoring_protocol"]) == (True, "live", MOVES)
    assert served["score_status"] == "scoring_protocol_retired"
    assert served["scorer_version"] == "1.0.0" and served["score_result_id"]
    assert {key: served[key] for key in ("session_record", "dimension_scores", "overall_score", "objective_metrics")} == (
        dict.fromkeys(("session_record", "dimension_scores", "overall_score", "objective_metrics"))
    )
    assert version["score_status"] is None
    assert (version["served"], version["run_mode"], version["scoring_protocol"]) == (False, "lab_import", "steps_v1")
    assert version["session_record"] == steps
    assert list(version["session_record"]) == list(steps)
    assert version["scorer_version"] == ENGINE_SHA
    assert version["dimension_scores"]["delegation"] == {"display_whole_number_out_of_5": 3, "raw_0_1": 0.6}


def test_steps_row_exports_the_record_fields_and_nothing_else(client, admin_headers):
    _, _, version_run, response = _seed_versions(
        client,
        admin_headers,
        steps_record=record(lab_run_id="lab-run-1"),
        moves_record={"scorer_version": "1.0.0"},
    )
    with _archive(response) as archive:
        row = next(row for row in _jsonl(archive, "records/scores.jsonl") if row["score_run_id"] == version_run)
    exported = row["session_record"]
    assert list(exported) == STEPS_RECORD_KEYS
    assert exported["version_label"] == "recovery_day_v1" and exported["lab_run_id"] == "lab-run-1"
    assert exported["order_rule"] == "hash"
    assert sorted(exported["dimension_order"]) == ["delegation", "description", "diligence", "discernment"]
    assert exported["pins"].keys() == PIN_KEYS
    assert exported["dimensions"].keys() == {"delegation", "description", "diligence", "discernment"}
    for dimension in exported["dimensions"].values():
        assert dimension.keys() == DIMENSION_KEYS
        assert dimension["cannot_assess"] == [{"item": "des_2", "reason": "absent_record"}]
    assert not {"adaptive_level", "move_inventory_version", "adaptive_labels", "dimension_evidence"} & row.keys()


def test_no_confidence_or_certainty_leaves_in_any_derived_row(client, admin_headers):
    steps = record(lab_run_id="lab-run-1")
    steps["certainty"] = 2
    steps["dimensions"]["delegation"]["certainty"] = 1
    moves = {"scorer_version": "1.0.0", "judge": {"confidence": 0.8, "levelCertainty": 2, "level": 3}}
    _, served_run, version_run, response = _seed_versions(
        client,
        admin_headers,
        steps_record=steps,
        moves_record=moves,
    )
    with _archive(response) as archive:
        records = {name: _jsonl(archive, name) for name in archive.namelist() if name.startswith("records/")}
        schema = json.loads(archive.read("schema/records.json"))
    assert _hidden_keys(records) == []
    assert _hidden_keys(schema) == []
    rows = {row["score_run_id"]: row for row in records["records/scores.jsonl"]}
    assert rows[served_run]["session_record"] is None
    assert rows[version_run]["objective_metrics"] == {"checks": 2}
    assert list(rows[version_run]["session_record"]) == STEPS_RECORD_KEYS


@pytest.mark.parametrize(
    "stored",
    [
        None,
        {**record(), "answers": {"description": "synthetic answer text"}},
        record(dimensions={name: {"level": 3} for name in ("delegation", "description", "diligence", "discernment")}),
    ],
    ids=["no_record", "answer_text", "dimension_without_counts"],
)
def test_steps_row_outside_the_record_contract_fails_the_export(stored, caplog):
    from app.services.research_exports import ResearchExportUnavailableError, _score_record

    row = SimpleNamespace(
        scoring_protocol="steps_v1",
        session_record=stored,
        dimension_scores={},
        dimension_evidence={},
        trigger_evidence={},
        adaptive_feedback_pair=None,
        model_id="synthetic-model",
        needs_human_review=False,
        objective_metrics={},
        overall_score=None,
        rubric_version="recovery_day_v1",
        id="score",
        score_run_id="run",
        scored_at=None,
        scorer_version=ENGINE_SHA,
        session_id="session",
        task_family_version="1",
        trigger_codes=[],
    )
    with caplog.at_level(logging.WARNING, logger="aiw.research_exports"):
        with pytest.raises(ResearchExportUnavailableError) as raised:
            _score_record(row)
    assert raised.value.record_class == "scores"
    assert "record_class=scores error_type=ValidationError" in caplog.text
    assert "synthetic answer text" not in caplog.text


def test_a_run_committed_between_the_run_and_score_reads_stays_out_of_the_export(client, admin_headers, monkeypatch):
    from app.services import research_exports

    read_rows, late_run = research_exports._session_rows, str(uuid4())

    def commit_a_run_before_the_score_read(db, *, record_class, **query):
        if record_class == "scores":
            session_id = query["session_ids"][0]
            with SessionLocal.begin() as other:
                other.add(
                    ScoreRunModel(
                        id=late_run,
                        tenant_id="tenant_a",
                        session_id=session_id,
                        scorer_version=ENGINE_SHA,
                        rubric_record_id="rubric-1",
                        rubric_version="recovery_day_v1",
                        status="completed",
                        is_current=False,
                        mode="lab_import",
                    )
                )
                other.flush()
                other.add(
                    _score_row(
                        session_id=session_id,
                        run_id=late_run,
                        protocol=LEGACY,
                        session_record=None,
                        scorer_version=ENGINE_SHA,
                    )
                )
        return read_rows(db, record_class=record_class, **query)

    monkeypatch.setattr(research_exports, "_session_rows", commit_a_run_before_the_score_read)
    *_, response = _seed_versions(
        client,
        admin_headers,
        steps_record=record(lab_run_id="lab-run-1"),
        moves_record={"scorer_version": "1.0.0"},
    )
    assert response.content[:2] == b"PK", response.text  # a failed export job returns its status, not a zip
    with _archive(response) as archive:
        run_ids = {row["id"] for row in _jsonl(archive, "records/score_runs.jsonl")}
        scores = _jsonl(archive, "records/scores.jsonl")
    with SessionLocal() as db:
        assert db.get(ScoreRunModel, late_run) is not None
    assert len(scores) == 3 and {row["score_run_id"] for row in scores} <= run_ids
    assert late_run not in run_ids
