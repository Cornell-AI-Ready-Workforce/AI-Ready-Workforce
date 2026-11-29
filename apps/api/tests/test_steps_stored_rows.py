"""Stored steps_v1 rows with non-current pins serve, export and refuse as on origin/main (W4 item 24).

The expected reads (fixtures/steps_stored_rows.json) were captured before scoring steps versions 2 to 5
were deleted. StepsSessionRecord forbids extra fields, so a stored row
cannot name a steps version. A row edited to name version 2, 3, 4 or 5 still serves both reports and
its candidate-data row; the derived research export refuses it in _score_record with
ResearchExportUnavailableError("scores") and logs the scores validation diagnostic. Synthetic data only.

Capture the fixture again from the worktree root. <revision> is a revision before that removal.
<dir> is a new empty directory and <venv> is this worktree's .venv. PYTHONPATH makes the archive's
app and aiw_scoring load instead of this tree's:

    mkdir <dir> && git archive <revision> | tar -x -C <dir>
    cp apps/api/tests/test_steps_stored_rows.py <dir>/apps/api/tests/
    cd <dir> && AIW_CAPTURE_STEPS_STORED_ROWS=1 AIW_TEST_REQUIRE_DB=1 \
        PYTHONPATH=packages/aiw-scoring/src:apps/api <venv>/bin/python -m pytest apps/api/tests/test_steps_stored_rows.py
    cp <dir>/apps/api/tests/fixtures/steps_stored_rows.json apps/api/tests/fixtures/
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from uuid import UUID

import pytest
from aiw_scoring.engine_api import version_pins

from research_export_helpers import export_job, research_export_storage  # noqa: F401

from app.db.session import SessionLocal
from app.models.entities import ScoreResultModel
from app.schemas.contracts import Interpretation, Report
from helpers import persist_scored_result, steps_score
from test_score_protocols import ENGINE_SHA
from test_ws19_research_exports import _archive, _jsonl, _seed_attempt_pair

pytestmark = pytest.mark.usefixtures("research_export_storage")

FIXTURE = Path(__file__).parent / "fixtures/steps_stored_rows.json"
CAPTURE = os.environ.get("AIW_CAPTURE_STEPS_STORED_ROWS") == "1"
IDS = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:?\d{2})?")


def _stable(value):
    """Replace ids and times, which change on every run, with placeholders."""
    text = TIME.sub("<time>", IDS.sub("<id>", json.dumps(value, sort_keys=True)))
    return json.loads(text)


def _get(client, url, headers):
    """The response, or the class and text of the error the app raised for it."""
    try:
        return client.get(url, headers=headers)
    except Exception as error:  # The raised error is the observed refusal.
        return [type(error).__name__, str(error)]


def _expect(path, observed):
    """Compare with the fixture entry at path; in capture mode, write observed there instead."""
    data = json.loads(FIXTURE.read_text()) if FIXTURE.exists() else {}
    node = data
    for key in path[:-1]:
        node = node.setdefault(key, {}) if CAPTURE else node[key]
    if CAPTURE:
        node[path[-1]] = observed
        FIXTURE.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")
    else:
        assert observed == node[path[-1]]


def _refusals(monkeypatch):
    """Record each error that research_exports._score_record raises: class, text and record class."""
    from app.services import research_exports

    seen, score_record = [], research_exports._score_record

    def spy(row):
        try:
            return score_record(row)
        except Exception as error:
            entry = [type(error).__name__, str(error), getattr(error, "record_class", None)]
            if entry not in seen:
                seen.append(entry)
            raise

    monkeypatch.setattr(research_exports, "_score_record", spy)
    return seen


def _reads(client, run_id, session_id, *, reviewer_headers, admin_headers, operator_headers, monkeypatch, caplog):
    reads = {}
    refusals = _refusals(monkeypatch)
    for name, url in (("report", "/v1/reports/"), ("employer_report", "/v1/employer/reports/")):
        response = _get(client, url + session_id, reviewer_headers)
        if isinstance(response, list):
            reads[name] = response
            continue
        body = response.json()
        reads[name] = [response.status_code, body.get("score_result", body)]
    for kind in ("raw", "derived"):
        url = f"/v1/assessment-runs/{run_id}/research-export/{kind}"
        reads[f"{kind}_export"] = _score_rows(export_job(client, url, headers=admin_headers), session_id)
    candidate = _get(client, "/v1/operator/candidate-data.zip", operator_headers)
    reads["candidate_data"] = candidate if isinstance(candidate, list) else _score_rows(candidate, session_id)
    reads["score_record_refusals"] = refusals
    reads["export_diagnostics"] = sorted(
        {record.getMessage() for record in caplog.records if record.name == "aiw.research_exports"}
    )
    return _stable(reads)


def _score_rows(response, session_id):
    """The status, then each JSONL file's rows of this session that carry a session_record."""
    if response.status_code != 200 or not response.content.startswith(b"PK"):
        return [response.status_code, response.json()]
    with _archive(response) as archive:
        files = {
            name: [row for row in _jsonl(archive, name) if row.get("session_id") == session_id and "session_record" in row]
            for name in archive.namelist() if name.endswith(".jsonl")
        }
    return [200, {name: rows for name, rows in files.items() if rows}]


def _store(client, admin_headers):
    """A served steps_v1 row and its report, as the score job stores them, for an export run session."""
    run, session_ids = _seed_attempt_pair(client, admin_headers)
    session_id = UUID(session_ids[0])
    score = steps_score(session_id)
    persist_scored_result(session_id, score, report=Report(
        session_id=session_id, score_result=score, interpretation=Interpretation(summary="Stored steps report."),
    ))
    return run["id"], session_ids[0]




def test_stored_rows_carry_non_current_pins():
    pins = steps_score(UUID(int=1)).session_record.pins.model_dump()
    assert {key: pins[key] for key in version_pins()} != version_pins()
    assert pins["engine_sha"] == ENGINE_SHA


def test_a_stored_steps_row_serves_and_exports_as_on_main(
    client, reviewer_headers, admin_headers, operator_headers, monkeypatch, caplog
):
    caplog.set_level(logging.WARNING, logger="aiw.research_exports")
    run_id, session_id = _store(client, admin_headers)
    reads = _reads(
        client, run_id, session_id, reviewer_headers=reviewer_headers, admin_headers=admin_headers,
        operator_headers=operator_headers, monkeypatch=monkeypatch, caplog=caplog,
    )
    _expect(("served",), reads)


@pytest.mark.parametrize("version", [2, 3, 4, 5])
def test_a_stored_row_that_names_a_steps_version_refuses_as_on_main(
    client, reviewer_headers, admin_headers, operator_headers, monkeypatch, caplog, version
):
    caplog.set_level(logging.WARNING, logger="aiw.research_exports")
    run_id, session_id = _store(client, admin_headers)
    with SessionLocal.begin() as db:
        row = db.query(ScoreResultModel).filter_by(session_id=session_id).one()
        row.session_record = {**row.session_record, "steps_version": version}
    reads = _reads(
        client, run_id, session_id, reviewer_headers=reviewer_headers, admin_headers=admin_headers,
        operator_headers=operator_headers, monkeypatch=monkeypatch, caplog=caplog,
    )
    assert reads["score_record_refusals"] == [["ResearchExportUnavailableError", "scores", "scores"]]
    assert reads["export_diagnostics"] == [
        "research export record fetch failed record_class=scores error_type=ValidationError"
    ]
    _expect(("refused", str(version)), reads)
