from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from uuid import UUID, uuid4

from app.services.calibration_sample import evaluate_calibration_sample
from test_calibration_sample import FilteredRows


FAMILY_A = UUID("10000000-0000-0000-0000-000000000001")
FAMILY_B = UUID("20000000-0000-0000-0000-000000000002")


class FakeStore:
    def __init__(self) -> None:
        self.assessment_runs: dict[str, dict] = FilteredRows()
        self.assessment_participants: dict[str, dict] = FilteredRows()
        self.scores: dict[str, dict] = {}
        self.reports: dict[str, dict] = {}
        self.calibration_scores: dict[str, dict] = FilteredRows()
        self.calibration_adjudications: dict[str, dict] = FilteredRows()


def _load_check_script():
    script_path = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "check_calibration_sample.py"
    )
    spec = importlib.util.spec_from_file_location(
        "check_calibration_sample_for_test",
        script_path,
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _seed_ready_session(
    store: FakeStore,
    *,
    family_id: UUID,
    tenant_id: str = "org_aiw-demo",
) -> str:
    run_id = str(uuid4())
    participant_id = str(uuid4())
    session_id = str(uuid4())
    store.assessment_runs[run_id] = {
        "id": run_id,
        "tenant_id": tenant_id,
        "task_family_id": str(family_id),
    }
    store.assessment_participants[participant_id] = {
        "id": participant_id,
        "tenant_id": tenant_id,
        "run_id": run_id,
        "session_id": session_id,
    }
    store.reports[session_id] = {
        "session_id": session_id,
        "tenant_id": tenant_id,
    }
    review_ids: list[str] = []
    for reviewer_id in ("reviewer_a", "reviewer_b"):
        score_id = str(uuid4())
        review_id = f"review:{session_id}:{reviewer_id}"
        review_ids.append(review_id)
        store.calibration_scores[score_id] = {
            "id": score_id,
            "review_id": review_id,
            "tenant_id": tenant_id,
            "session_id": session_id,
            "reviewer_id": reviewer_id,
            "review_mode": "blind_calibration",
            "blindness_receipt": {
                "receipt_id": f"receipt:{session_id}:{reviewer_id}",
                "policy_version": "1.0",
                "instrument_hash": f"instrument:{session_id}",
                "rubric_version": "rubric-v1",
                "candidate_identity_hidden": True,
                "model_score_hidden": True,
                "cohort_context_hidden": True,
                "other_raters_hidden": True,
                "telemetry_hidden": True,
                "rubric_started_unrated": True,
            },
            "composite_score": 4.0,
            "dimension_scores": [
                {"name": "Task framing", "weight": 100, "score": 4}
            ],
        }
    store.calibration_adjudications[session_id] = {
        "id": f"adjudication:{session_id}",
        "tenant_id": tenant_id,
        "session_id": session_id,
        "classification": "no_material_disagreement",
        "adjudicator_note": "The blind ratings were reviewed against the frozen anchors.",
        "dimension_scores": [
            {"name": "Task framing", "weight": 100, "score": 4}
        ],
        "blind_review_ids": review_ids,
        "instrument_hash": f"instrument:{session_id}",
        "rubric_version": "rubric-v1",
        "model_id": "model-v1",
    }
    return session_id


def test_calibration_sample_can_target_one_task_family() -> None:
    store = FakeStore()
    selected_session = _seed_ready_session(store, family_id=FAMILY_A)
    _seed_ready_session(store, family_id=FAMILY_B)

    status = evaluate_calibration_sample(
        store,
        tenant_id="org_aiw-demo",
        min_sessions=1,
        min_raters_per_session=2,
        task_family_id=FAMILY_A,
    )

    assert status.ok is True
    assert status.task_family_id == FAMILY_A
    assert status.ready_session_ids == [selected_session]


def test_calibration_check_passes_family_id_to_evaluator(
    monkeypatch,
    capsys,
) -> None:
    script = _load_check_script()
    captured: dict[str, object] = {}

    class ReadyStatus:
        ok = True
        reason = "calibration_sample_ready"
        task_family_id = FAMILY_A
        sessions_with_required_raters = 1
        min_sessions = 1
        scored_assessment_session_count = 1
        unique_reviewer_count = 2
        min_raters_per_session = 2
        remaining_scored_assessment_sessions = 0
        remaining_rater_assignments = 0
        next_action = "ready_for_claim_boundary_review"
        incomplete_sessions: list[object] = []
        collection_actions: list[object] = []

        def model_dump(self) -> dict:
            return {"ok": True}

    def fake_evaluate(*args, **kwargs):
        captured.update(kwargs)
        return ReadyStatus()

    monkeypatch.setattr(script, "load_local_runtime_env", lambda: None)
    monkeypatch.setattr(script, "evaluate_calibration_sample", fake_evaluate)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "check_calibration_sample.py",
            "--tenant-id",
            "org_aiw-demo",
            "--task-family-id",
            str(FAMILY_A),
            "--min-sessions",
            "1",
        ],
    )

    assert script.main() == 0
    assert captured["task_family_id"] == FAMILY_A
    assert f"task_family_id={FAMILY_A}" in capsys.readouterr().out
