from __future__ import annotations

import hashlib
import json
import socket
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401

from app.services.pilot_reconstruction import PilotReconstructionError, reconstruct_pilot
from app.services.candidate_workspace_tool_invocations import complete_tool_invocation
from scripts import pilot_reconstruction
from workspace_helpers import seed_requested_tool_invocation


@pytest.mark.parametrize("kind", ["raw", "derived"])
@pytest.mark.usefixtures("research_export_storage")
def test_pilot_reader_reads_generated_14_and_checks_schema_members(client, admin_headers, tmp_path, kind):
    from app.services.pilot_reconstruction import _read_archive
    from test_ws19_research_exports import _seed_attempt_pair

    run, session_ids = _seed_attempt_pair(client, admin_headers)
    plan = {"items": [{"id": "one", "label": "Inspect", "status": "pending"}]}
    invocation = seed_requested_tool_invocation(
        invocation_id=str(uuid4()), tenant_id="tenant_a", session_id=session_ids[0],
        assistant_turn_id=str(uuid4()), request_message_id="message-1", step_index=0,
        provider_tool_call_id="historical-todo", tool_name="todo", arguments=plan,
    )
    complete_tool_invocation(invocation["invocation_id"], result=plan)
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/{kind}", headers=admin_headers)
    assert response.status_code == 200, response.text
    path = tmp_path / f"{kind}.zip"
    path.write_bytes(response.content)
    exported = _read_archive(path, kind)
    assert exported.manifest["export_schema_version"] == "1.11"
    assert {row["session_id"] for row in exported.manifest["sessions"]} == set(session_ids)
    assert all("/" not in name for name in exported.records)
    if kind == "raw":
        from app.services.platform_operator_exports import read_tenant_candidate_data

        row = next(row for row in exported.records["workspace_tool_invocations"] if row["tool_name"] == "todo")
        assert row["arguments"] == row["result"] == plan
        assert row["status"] == "completed"
        files = read_tenant_candidate_data("tenant_a")
        operator_rows = map(json.loads, files["tables/candidate_workspace_tool_invocations.jsonl"].splitlines())
        operator_row = next(row for row in operator_rows if row["invocation_id"] == invocation["invocation_id"])
        assert operator_row["tool_name"] == "todo"
        assert operator_row["arguments"] == operator_row["result"] == plan
    else:
        assert "workspace_tool_invocations" not in exported.records
    # Keep tampering local to each reader test so each parser's checksum path is exercised.
    with ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    for changed_member in ("README.md", "schema/events.json", "schema/records.json"):
        with ZipFile(path, "w") as archive:
            for name, body in members.items():
                archive.writestr(name, body + b"\n" if name == changed_member else body)
        with pytest.raises(PilotReconstructionError, match="checksum mismatch"):
            _read_archive(path, kind)


def _archive(path: Path, kind: str, sessions: list[dict], records: dict[str, list[dict]], *, schema_version: str = "1.0") -> None:
    files = {
        f"records/{name}.jsonl": b"".join(
            (json.dumps(row, sort_keys=True) + "\n").encode() for row in rows
        )
        for name, rows in records.items()
    }
    manifest = {
        "checksums_scope": "all archive members except manifest.json",
        "export_kind": kind,
        "export_schema_version": schema_version,
        "files": {
            name: {"row_count": len(records[name[8:-6]]), "sha256": hashlib.sha256(body).hexdigest()}
            for name, body in files.items()
        },
        "layout": "per_run_record_class_jsonl",
        "run_id": "run-1",
        "sessions": sessions,
    }
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, sort_keys=True))
        for name, body in files.items():
            archive.writestr(name, body)


def _pair(tmp_path: Path, *, attempts: tuple[int, ...] = (1, 2), llm: list[dict] | None = None):
    sessions = [
        {
            "attempt_group_id": "group-1",
            "attempt_index": attempt,
            "attempt_role": "baseline_evidence" if attempt == 1 else "final_memo",
            "participant_email": "direct@example.test",
            "participant_id": f"participant-{attempt}",
            "session_id": f"session-{attempt}",
        }
        for attempt in attempts
    ]
    raw_records = {
        "artifact_revisions": [],
        "artifacts": [],
        "changesets": [],
        "deliverables": [],
        "events": [{"session_id": "session-1", "stream_position": 1, "trust_class": "server_asserted"}],
        "llm_calls": llm or [],
        "participants": [{"session_id": f"session-{attempt}", "participant_email": "direct@example.test"} for attempt in attempts],
        "sessions": [{"id": f"session-{attempt}"} for attempt in attempts],
        "submissions": [{"session_id": f"session-{attempt}", "final_response": "<script>alert(1)</script>"} for attempt in attempts],
        "workspace_dictation_recordings": [],
        "workspace_messages": [
            {
                "session_id": "session-1",
                "body": "A & B; direct@example.test; other@example.test",
            }
        ],
        "workspace_tool_invocations": [{"session_id": "session-1", "tool_name": "todo", "status": "completed"}],
    }
    derived_records = {
        "cross_attempt_links": [{"session_id": f"session-{attempt}", "attempt_index": attempt} for attempt in attempts],
        "employer_analysis": [],
        "participant_context": [{"session_id": "session-1", "participant_email": "direct@example.test"}],
        "reaction_responses": [],
        "scores": [{"session_id": f"session-{attempt}", "overall_score": {"raw_0_1": 0.5}} for attempt in attempts],
    }
    raw, derived = tmp_path / "raw.zip", tmp_path / "derived.zip"
    _archive(raw, "raw", sessions, raw_records)
    _archive(derived, "derived", sessions, derived_records)
    return raw, derived, sessions, raw_records, derived_records


def test_valid_pair_is_deterministic_escaped_and_excludes_direct_pii(tmp_path: Path) -> None:
    raw, derived, *_ = _pair(tmp_path)
    first = reconstruct_pilot(raw, derived)
    second = reconstruct_pilot(raw, derived)
    report, summary = first

    assert first == second
    assert summary["attempt_groups"] == {"group-1": "paired_A1_A2"}
    assert {row["dependency_state"] for row in summary["sessions"]} == {
        "complete_for_pilot_reconstruction"
    }
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in report
    assert "A &amp; B" in report
    assert "direct@example.test" not in report
    assert "other@example.test" not in report
    assert "participant_email" not in report
    assert "Pilot reconstruction" in report
    assert "&quot;tool_name&quot;: &quot;todo&quot;" in report
    assert "replay" not in report.lower()
    assert "causal learning" not in report.lower()


def test_a1_only_is_explicit(tmp_path: Path) -> None:
    raw, derived, *_ = _pair(tmp_path, attempts=(1,))
    _, summary = reconstruct_pilot(raw, derived)
    assert summary["attempt_groups"] == {"group-1": "A1_only"}


def test_session_digest_mismatch_is_reported_without_rejecting_pair(tmp_path: Path) -> None:
    raw, derived, sessions, raw_records, derived_records = _pair(tmp_path)
    raw_sessions = [{**row, "event_digest": "a" * 64} for row in sessions]
    derived_sessions = [{**row, "event_digest": ("b" if index == 0 else "a") * 64}
                        for index, row in enumerate(sessions)]
    _archive(raw, "raw", raw_sessions, raw_records, schema_version="1.1")
    _archive(derived, "derived", derived_sessions, derived_records, schema_version="1.1")

    report, summary = reconstruct_pilot(raw, derived)
    assert summary["sessions"][0]["event_digest_mismatch"] == {"raw": "a" * 64, "derived": "b" * 64}
    assert "event_digest_mismatch" not in summary["sessions"][1]
    assert "event_digest_mismatch" in report


@pytest.mark.parametrize("kind", ["raw", "derived"])
def test_pilot_reader_rejects_unknown_schema(tmp_path: Path, kind: str) -> None:
    from app.services.pilot_reconstruction import _read_archive

    path = tmp_path / f"{kind}.zip"
    _archive(path, kind, [], {}, schema_version="2.0")
    with pytest.raises(PilotReconstructionError, match="unsupported schema"):
        _read_archive(path, kind)


def test_session_identity_mismatch_still_rejects_pair(tmp_path: Path) -> None:
    raw, derived, sessions, _, derived_records = _pair(tmp_path)
    sessions[0]["participant_id"] = "different-participant"
    _archive(derived, "derived", sessions, derived_records)
    with pytest.raises(PilotReconstructionError, match="session manifests do not match"):
        reconstruct_pilot(raw, derived)


@pytest.mark.parametrize(
    ("llm", "expected"),
    [
        ([{"session_id": "session-1", "raw_body_purged_at": "2026-01-01"}], "purged"),
        ([{"session_id": "session-1", "prompt_body_available": False}], "legacy_unknown"),
    ],
)
def test_purged_and_legacy_dependencies_are_explicit(tmp_path: Path, llm: list[dict], expected: str) -> None:
    raw, derived, *_ = _pair(tmp_path, attempts=(1,), llm=llm)
    _, summary = reconstruct_pilot(raw, derived)
    assert summary["sessions"][0]["dependency_state"] == expected


def test_missing_selected_writer_is_incomplete(tmp_path: Path) -> None:
    raw, derived, sessions, raw_records, derived_records = _pair(tmp_path, attempts=(1,))
    raw_records.pop("workspace_messages")
    _archive(raw, "raw", sessions, raw_records)
    _, summary = reconstruct_pilot(raw, derived)
    assert summary["sessions"][0]["dependency_state"] == "incomplete"


def test_tampered_archive_fails_before_rendering(tmp_path: Path) -> None:
    raw, derived, *_ = _pair(tmp_path)
    with ZipFile(raw) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    members["records/events.jsonl"] = b'{"session_id":"changed"}\n'
    with ZipFile(raw, "w", ZIP_DEFLATED) as archive:
        for name, body in members.items():
            archive.writestr(name, body)
    with pytest.raises(PilotReconstructionError, match="checksum mismatch"):
        reconstruct_pilot(raw, derived)


def test_malformed_archive_is_invalid(tmp_path: Path) -> None:
    raw, derived, *_ = _pair(tmp_path)
    raw.write_bytes(b"not a zip")
    with pytest.raises(PilotReconstructionError, match="cannot verify raw archive") as error:
        reconstruct_pilot(raw, derived)
    assert error.value.dependency_state == "invalid"


def test_token_scan_fails_before_output(tmp_path: Path) -> None:
    raw, derived, sessions, raw_records, _ = _pair(tmp_path)
    raw_records["events"][0]["payload"] = {"magicLinkToken": "do-not-render"}
    _archive(raw, "raw", sessions, raw_records)
    with pytest.raises(PilotReconstructionError, match="sensitive authentication material") as error:
        reconstruct_pilot(raw, derived)
    assert "do-not-render" not in str(error.value)


def test_projection_does_not_call_network_provider_or_database(tmp_path: Path, monkeypatch) -> None:
    raw, derived, *_ = _pair(tmp_path, attempts=(1,))

    def forbidden(*args, **kwargs):
        raise AssertionError("external dependency called")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    report, summary = reconstruct_pilot(raw, derived)
    assert report
    assert summary["archive_verification"]["raw"]["verified"] is True


def test_cli_writes_html_and_machine_completeness(tmp_path: Path, monkeypatch) -> None:
    raw, derived, *_ = _pair(tmp_path, attempts=(1,))
    report = tmp_path / "report.html"
    completeness = tmp_path / "completeness.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "pilot_reconstruction",
            "--raw-archive", str(raw),
            "--derived-archive", str(derived),
            "--html-output", str(report),
            "--completeness-output", str(completeness),
        ],
    )
    assert pilot_reconstruction.main() == 0
    assert "Pilot reconstruction" in report.read_text()
    assert json.loads(completeness.read_text())["schema_version"] == "pilot_reconstruction_v1"
