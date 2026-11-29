import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from prompt_lab_fixtures import (
    PARTICIPANT_ID,
    case_for,
    export as export,
    save_export,
)
from scripts.prompt_lab.cases import Case


def test_missing_arm_boundary_reports_safe_names(export, tmp_path, monkeypatch):
    from app.services import candidate_workspace_assistant_turn
    from scripts.prompt_lab import worker
    from scripts.prompt_lab.cases import input_hash
    from scripts.prompt_lab.guard import RateLimitGuard
    from scripts.prompt_lab.storage import write_json
    import multiprocessing

    case = case_for(export[0])
    path = tmp_path / "frozen.json"
    write_json(path, {"frozen": {"value": {}}})
    frozen = dict(status="ok", path=str(path), input_sha256=input_hash(case))
    config = dict(
        arm="proposed",
        arm_sha="a" * 40,
        harness_sha="b" * 40,
        tree=str(Path(__file__).resolve().parents[3]),
        runtime={},
        out=str(tmp_path / "out"),
        workers=1,
        dry_run=True,
    )

    def run(case, frozen, ctx):
        from app.services.candidate_workspace_assistant_turn import run_candidate_workspace_assistant_turn

        return run_candidate_workspace_assistant_turn

    monkeypatch.setattr(worker, "get_adapter", lambda _: SimpleNamespace(run=run))
    monkeypatch.delattr(candidate_workspace_assistant_turn, "run_candidate_workspace_assistant_turn")
    result = worker.run_item(case, 1, frozen, config, RateLimitGuard(multiprocessing.get_context("spawn")))
    assert result["failure_code"] == "arm_boundary_missing"
    assert result["detail"] == {
        "module": "app.services.candidate_workspace_assistant_turn",
        "name": "run_candidate_workspace_assistant_turn",
    }


def test_prior_lookup_stays_inside_input_root_and_hashes_prior(export, tmp_path):
    from copy import deepcopy
    import shutil
    from uuid import UUID
    from scripts.prompt_lab.cases import input_hash
    from scripts.prompt_lab.errors import LabError
    from scripts.prompt_lab.packets import packet_scope

    _, records = export
    root = tmp_path / "pair"
    for name in ("prior", "current"):
        (root / name).mkdir(parents=True)
        save_export(root / name, {**records, "reports": []})
    current = deepcopy(records["sessions"][0])
    current["id"] = str(UUID(int=3))
    current["policy"]["source_session_id"] = records["sessions"][0]["id"]
    current["instrument_snapshot"]["attempt"].update(index=2, key="attempt_2")
    current["policy"]["attempt_index"] = 2
    records["participants"][0]["attempt_index"] = 2
    for name, rows in records.items():
        copied = [current] if name == "sessions" else [{**row, "session_id": current["id"]} for row in rows]
        (root / "current" / f"{name}.jsonl").write_text("".join(json.dumps(row) + "\n" for row in copied))
    blind = tmp_path / "blind"
    blind.mkdir()
    (blind / "index.csv").write_text(f"pid,t2_session\n{PARTICIPANT_ID},wrong-session\n")
    unrelated = tmp_path / "unrelated"
    unrelated.mkdir()
    (unrelated / "sessions.jsonl").write_text("{}\n{}\n")
    case = Case(
        id="pair",
        agent="assistant",
        origin="hand_written",
        input=dict(export=str(root), pid=PARTICIPANT_ID, task=2, turn=1),
    )
    ctx = SimpleNamespace(frozen_dir=tmp_path / "frozen")
    with packet_scope(case, ctx) as (selected, directories):
        assert selected["id"] == current["id"]
        assert directories[records["sessions"][0]["id"]].is_dir()
    first = input_hash(case)
    (root / "prior" / "llm_calls.jsonl").write_text("\n")
    assert input_hash(case) != first
    isolated = case.model_copy(update={"input": {**case.input, "export": str(root / "current")}})
    with packet_scope(isolated, ctx) as (_, directories):
        assert records["sessions"][0]["id"] not in directories
    shutil.copytree(root / "prior", root / "duplicate")
    with pytest.raises(LabError, match="prior_attempt_ambiguous"):
        with packet_scope(case, ctx):
            pass
