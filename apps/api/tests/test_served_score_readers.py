"""Browser readback checks the served score row from schema 1.8 and the current run on older exports."""

import hashlib
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_export_schema_script import _evidence_reader

SERVED = {"served": True, "run_mode": "live"}
VERSION = {"served": False, "run_mode": "lab_import"}
NOT_BOOL = {"served": "true", "run_mode": "live"}


def _readback_failure(monkeypatch, scores, schema_version="1.8"):
    """Run the browser readback's verify() on stub archives and a stub packet. Only a row that holds the stub
    packet's sha256 passes the readback's packet hash check. With the served row picked, verify() stops at the
    feedback check, because these records hold no feedback rows."""
    import scripts.generation_tooling as tooling
    import scripts.research_export_client as export_client
    import scripts.seed_qa_session as seed

    reader = _evidence_reader()
    monkeypatch.syspath_prepend(str(Path(reader.__file__).parent))
    import steps_packet_readback

    principal = {
        "organization_id": "tenant_a",
        "user_id": "user-1",
        "role": "admin",
        "id": "session-1",
        "policy": {"assessment_run_id": "run-1"},
    }
    runs = [
        {"id": "run-1", "session_id": "session-1", "is_current": True, "status": "completed", "job_id": "job-1"},
        {"id": "run-2", "session_id": "session-1", "is_current": False, "status": "completed", "job_id": "job-2"},
    ]
    derived = {"scores": [{"session_id": "session-1", **row} for row in scores], "score_runs": runs}
    archives = {
        "raw": ({"sessions": [{"session_id": "session-1"}]}, {"events": [], "participants": [PARTICIPANT]}),
        "derived": ({"export_schema_version": schema_version}, {**derived, "feedback_instances": []}),
    }
    client = SimpleNamespace(base_url="http://readback.test", headers={}, get=lambda path, step: principal)
    monkeypatch.setattr(seed, "load_local_runtime_env", lambda: None)
    monkeypatch.setattr(tooling, "client_from_args", lambda args: client)
    monkeypatch.setattr(export_client, "download_research_export", lambda url, *, kind, headers: kind)
    monkeypatch.setattr(reader, "archive_records", lambda response, kind, run_id, tenant_id: archives[response])
    monkeypatch.setattr(reader, "verify_digests", lambda raw_manifest, derived_manifest, events: None)
    jobs = [{"id": "job-1", "status": "completed"}]
    monkeypatch.setattr(reader, "persisted_jobs", lambda principal_session, session_id: jobs)
    monkeypatch.setattr(steps_packet_readback, "task1_packet", lambda raw, session_id, participant_id, record: (
        PACKET_TEXT, {"trace": [], "final": []}, {}))
    monkeypatch.setattr(steps_packet_readback, "task1_entry_sha256", lambda session_id, record: "entry")
    with pytest.raises(reader.EvidenceFailure) as failure:
        reader.verify("session-1", {})
    return str(failure.value)


PARTICIPANT = {"session_id": "session-1", "id": "participant-1", "attempt_index": 1}
PACKET_TEXT = "Synthetic steps packet of session-1"


def _readback_row(run_id, flags, *, packet=PACKET_TEXT):
    return {
        "score_run_id": run_id,
        "scoring_protocol": "steps_v1",
        "session_record": {"packet_sha256": hashlib.sha256(packet.encode()).hexdigest(), "entry_sha256": "entry"},
        **flags,
    }


FEEDBACK_CHECK = "Served/displayed feedback lost its current score-run join"
NO_SINGLE_ROW = "Current score run has no single score result"


@pytest.mark.parametrize(
    "scores, schema_version, message",
    [
        (
            [_readback_row("run-2", VERSION, packet="Another packet"), _readback_row("run-1", SERVED)],
            "1.8",
            FEEDBACK_CHECK,
        ),
        ([_readback_row("run-2", {}, packet="Another packet"), _readback_row("run-1", {})], "1.7", FEEDBACK_CHECK),
        ([_readback_row("run-1", VERSION)], "1.8", NO_SINGLE_ROW),
        ([_readback_row("run-2", SERVED)], "1.8", NO_SINGLE_ROW),
        ([_readback_row("run-1", SERVED), _readback_row("run-1", SERVED)], "1.8", "served_score_ambiguous"),
        ([_readback_row("run-1", {}), _readback_row("run-1", {})], "1.7", NO_SINGLE_ROW),
        ([_readback_row("run-1", NOT_BOOL)], "1.8", "served_flag_invalid"),
    ],
    ids=[
        "served_beside_version",
        "current_run_row_before_1_8",
        "no_served_row",
        "served_row_off_the_current_run",
        "two_served_rows",
        "two_current_run_rows_before_1_8",
        "served_not_bool",
    ],
)
def test_browser_readback_needs_one_served_row_on_the_current_run(monkeypatch, scores, schema_version, message):
    assert _readback_failure(monkeypatch, scores, schema_version) == message
