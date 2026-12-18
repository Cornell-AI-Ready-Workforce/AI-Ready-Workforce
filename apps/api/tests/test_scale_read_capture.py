"""Keep plan samples specific to the participant operation that made the query."""
from types import SimpleNamespace

from scripts import scale_read_checks


def test_identical_event_reads_preserve_each_participant_operation(monkeypatch):
    captured = {}
    for elapsed, callers in enumerate((
        ("list_timebox_events",),
        ("save_candidate_workspace_revision", "list_timebox_events"),
        ("availability", "_closed"),
        ("availability",),
        ("read_chat", "_closed"),
        ("read_chat",),
    )):
        frames = [SimpleNamespace(name=name, filename="/apps/api/app/reads.py", lineno=42) for name in callers]
        monkeypatch.setattr("traceback.extract_stack", lambda: frames)
        scale_read_checks.capture_statement(captured, {
            "sql": "SELECT event_logs.id FROM event_logs WHERE event_logs.event_type = %s",
            "settings": {"app.current_tenant_id": "a"},
            "returned_rows": int(elapsed == 3),
            "elapsed_ms": elapsed,
        })

    samples = {sample["participant_read"]: sample for sample in captured.values()}
    assert set(samples) == {"timebox", "save_timebox", "chat_closed", "chat_opened"}
    assert samples["chat_closed"]["executions"] == samples["chat_opened"]["executions"] == 2
    assert samples["chat_opened"]["returned_rows"] == 1
    assert samples["chat_closed"]["elapsed_ms"] == 4


def test_session_setup_does_not_count_as_identity_evidence():
    callers = [SimpleNamespace(name="_assessment_identities")]
    assert scale_read_checks.participant_read("SELECT set_config('app.current_tenant_id', %s, true)", callers) is None
    lookup = "SELECT assessment_participants.id FROM assessment_participants WHERE assessment_participants.run_id = %s"
    assert scale_read_checks.participant_read(lookup, callers) == "participant_identity"
