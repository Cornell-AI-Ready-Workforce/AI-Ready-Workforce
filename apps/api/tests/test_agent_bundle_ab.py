from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from research_export_helpers import export_job, research_export_storage  # noqa: F401

from app.services.agent_bundle_ab import (
    BudgetExceededError,
    BudgetLedger,
    ExportValidationError,
    _assistant_turns,
    build_ab_packets,
    qualify_export_pair,
    read_verified_export,
    pricing_preflight,
    stable_blind_mapping,
)
from scripts.download_agent_bundle_ab import main as download_main


@pytest.mark.usefixtures("research_export_storage")
@pytest.mark.parametrize("kind", ["raw", "derived"])
def test_verified_export_reads_generated_14_and_checks_schema_members(client, admin_headers, tmp_path, kind):
    from test_ws19_research_exports import _seed_attempt_pair

    run, session_ids = _seed_attempt_pair(client, admin_headers)
    response = export_job(client, f"/v1/assessment-runs/{run['id']}/research-export/{kind}", headers=admin_headers)
    assert response.status_code == 200, response.text
    path = tmp_path / f"{kind}.zip"
    path.write_bytes(response.content)
    exported = read_verified_export(path, expected_kind=kind)
    assert exported.manifest["export_schema_version"] == "1.11"
    assert {row["session_id"] for row in exported.manifest["sessions"]} == set(session_ids)
    assert all("/" not in name for name in exported.records)
    with ZipFile(path) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    for changed_member in ("README.md", "schema/events.json", "schema/records.json"):
        with ZipFile(path, "w") as archive:
            for name, body in members.items():
                archive.writestr(name, body + b"\n" if name == changed_member else body)
        with pytest.raises(ExportValidationError, match="member_checksum_mismatch"):
            read_verified_export(path)


def _write_export(
    path: Path,
    *,
    kind: str,
    run_id: str,
    rows: dict[str, list[dict[str, object]]],
    schema_version: str = "1.0",
) -> str:
    files = {
        f"records/{name}.jsonl": ("".join(json.dumps(row, sort_keys=True) + "\n" for row in values)).encode()
        for name, values in rows.items()
    }
    manifest = {
        "checksums_scope": "all archive members except manifest.json",
        "export_kind": kind,
        "export_schema_version": schema_version,
        "files": {
            name: {
                "row_count": len(rows[name.removeprefix("records/").removesuffix(".jsonl")]),
                "sha256": hashlib.sha256(body).hexdigest(),
            }
            for name, body in files.items()
        },
        "generated_at": "2026-08-29T12:00:00+00:00",
        "layout": "per_run_record_class_jsonl",
        "run_id": run_id,
        "sessions": [{"session_id": "session-1"}],
    }
    with ZipFile(path, "w", compression=ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, sort_keys=True))
        for name, body in files.items():
            archive.writestr(name, body)
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("kind", ["raw", "derived"])
def test_verified_export_rejects_unknown_schema(tmp_path: Path, kind: str) -> None:
    path = tmp_path / f"{kind}.zip"
    _write_export(path, kind=kind, run_id="run-1", rows={}, schema_version="2.0")
    with pytest.raises(ExportValidationError, match="export_schema_unsupported"):
        read_verified_export(path, expected_kind=kind)


def _pair(tmp_path: Path) -> tuple[Path, Path, str, str]:
    raw = tmp_path / "raw.zip"
    derived = tmp_path / "derived.zip"
    raw_sha = _write_export(
        raw,
        kind="raw",
        run_id="run-1",
        rows={
            "sessions": [
                {
                    "id": "session-1",
                    "candidate_id": "qa-aws-7",
                    "status": "completed",
                    "policy": {
                        "workspace_runtime": "candidate_workspace",
                        "participant_email": "qa-participant@example.invalid",
                    },
                    "instrument_snapshot": {
                        "task_prompt": "Prepare the update.",
                        "rubric": {"secret_anchor": "reviewer only"},
                        "pack": {"materials": []},
                        "simulation_spec": {"materials": []},
                    },
                    "final_response": "Submitted memo",
                    "raw_content_purged_at": None,
                    "updated_at": "2026-08-29T12:10:00+00:00",
                }
            ],
            "workspace_messages": [
                {
                    "session_id": "session-1",
                    "message_id": "m1",
                    "role": "candidate",
                    "body": "Draft the update from the source.",
                    "seq": 1,
                    "created_at": "2026-08-29T12:01:00+00:00",
                    "metadata": {"context_item_ids": ["ctx-1"]},
                },
                {
                    "session_id": "session-1",
                    "message_id": "m2",
                    "role": "assistant",
                    "body": "Historical assistant output",
                    "seq": 2,
                    "created_at": "2026-08-29T12:02:00+00:00",
                    "metadata": {"assistant_turn_id": "turn-1"},
                },
                {
                    "session_id": "session-1",
                    "message_id": "m3",
                    "role": "candidate",
                    "body": "Now calculate the total and update the memo.",
                    "seq": 3,
                    "created_at": "2026-08-29T12:05:00+00:00",
                    "metadata": {},
                },
                {
                    "session_id": "session-1",
                    "message_id": "m4",
                    "role": "assistant",
                    "body": "Later historical output",
                    "seq": 4,
                    "created_at": "2026-08-29T12:06:00+00:00",
                    "metadata": {"assistant_turn_id": "turn-2"},
                },
            ],
            "workspace_context_items": [
                {
                    "session_id": "session-1",
                    "context_item_id": "ctx-1",
                    "source_kind": "artifact_revision",
                    "source_id": "artifact-1",
                    "source_revision_id": "rev-1",
                    "source_content_hash": hashlib.sha256(b"Initial source").hexdigest(),
                    "segments": [
                        {
                            "text_node_id": "content",
                            "start_utf16": 0,
                            "end_utf16": 7,
                            "quote_sha256": hashlib.sha256(b"Initial").hexdigest(),
                        }
                    ],
                    "consumed_by_request_message_id": "m1",
                    "created_at": "2026-08-29T12:00:30+00:00",
                }
            ],
            "artifacts": [
                {
                    "session_id": "session-1",
                    "artifact_id": "artifact-1",
                    "artifact_type": "document_v1",
                    "title": "Memo",
                    "status": "active",
                    "created_at": "2026-08-29T12:00:00+00:00",
                }
            ],
            "artifact_revisions": [
                {
                    "session_id": "session-1",
                    "artifact_id": "artifact-1",
                    "revision_id": "rev-1",
                    "revision_number": 1,
                    "content": "Initial source",
                    "content_hash": hashlib.sha256(b"Initial source").hexdigest(),
                    "metadata": {"path": "memo.md"},
                    "creation_reason": "system_seed",
                    "content_purged_at": None,
                    "created_at": "2026-08-29T12:00:00+00:00",
                },
                {
                    "session_id": "session-1",
                    "artifact_id": "artifact-1",
                    "revision_id": "rev-2",
                    "revision_number": 2,
                    "content": "Future candidate revision",
                    "content_hash": "hash-2",
                    "metadata": {"path": "memo.md"},
                    "creation_reason": "candidate_save",
                    "content_purged_at": None,
                    "created_at": "2026-08-29T12:04:00+00:00",
                },
            ],
            "events": [
                {
                    "session_id": "session-1",
                    "stream_position": 1,
                    "event_type": "session_started",
                    "occurred_at": "2026-08-29T12:00:00+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "session_lifecycle",
                    "actor": "system",
                    "payload": {"source": "preflight_accepted"},
                },
                {
                    "session_id": "session-1",
                    "stream_position": 2,
                    "event_type": "workspace_message_appended",
                    "occurred_at": "2026-08-29T12:01:00+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "candidate_workspace",
                    "actor": "candidate",
                    "payload": {"message_id": "m1", "candidate_id": "qa-aws-7"},
                },
                {
                    "session_id": "session-1",
                    "stream_position": 3,
                    "event_type": "assistant_turn_started",
                    "occurred_at": "2026-08-29T12:01:01+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "assistant",
                    "actor": "assistant",
                    "payload": {"request_message_id": "m1", "assistant_turn_id": "turn-1"},
                },
                {
                    "session_id": "session-1",
                    "stream_position": 4,
                    "event_type": "assistant_turn_completed",
                    "occurred_at": "2026-08-29T12:02:00+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "assistant",
                    "actor": "assistant",
                    "payload": {
                        "request_message_id": "m1",
                        "assistant_turn_id": "turn-1",
                        "outcome_kind": "assistant_message",
                        "assistant_message_id": "m2",
                    },
                },
                {
                    "session_id": "session-1",
                    "stream_position": 5,
                    "event_type": "workspace_message_appended",
                    "occurred_at": "2026-08-29T12:02:00+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "assistant",
                    "actor": "assistant",
                    "payload": {"message_id": "m2"},
                },
                {
                    "session_id": "session-1",
                    "stream_position": 6,
                    "event_type": "artifact_revision_saved",
                    "occurred_at": "2026-08-29T12:04:00+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "candidate_workspace",
                    "actor": "candidate",
                    "payload": {"revision_id": "rev-2"},
                },
                {
                    "session_id": "session-1",
                    "stream_position": 7,
                    "event_type": "workspace_message_appended",
                    "occurred_at": "2026-08-29T12:05:00+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "candidate_workspace",
                    "actor": "candidate",
                    "payload": {"message_id": "m3"},
                },
                {
                    "session_id": "session-1",
                    "stream_position": 8,
                    "event_type": "assistant_turn_started",
                    "occurred_at": "2026-08-29T12:05:01+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "assistant",
                    "actor": "assistant",
                    "payload": {"request_message_id": "m3", "assistant_turn_id": "turn-2"},
                },
                {
                    "session_id": "session-1",
                    "stream_position": 9,
                    "event_type": "assistant_turn_completed",
                    "occurred_at": "2026-08-29T12:06:00+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "assistant",
                    "actor": "assistant",
                    "payload": {
                        "request_message_id": "m3",
                        "assistant_turn_id": "turn-2",
                        "outcome_kind": "assistant_message",
                        "assistant_message_id": "m4",
                    },
                },
                {
                    "session_id": "session-1",
                    "stream_position": 10,
                    "event_type": "session_submitted",
                    "occurred_at": "2026-08-29T12:08:00+00:00",
                    "schema_version": "0.3.0",
                    "trust_class": "server_authoritative",
                    "producer": "session_lifecycle",
                    "actor": "system",
                    "payload": {},
                },
            ],
            "workspace_tool_invocations": [],
            "llm_calls": [
                {
                    "session_id": "session-1",
                    "agent_type": "assistant",
                    "model_id_called": "gemini/gemini-3.7-flash",
                    "model_id_served": "gemini/gemini-3.7-flash",
                    "prompt_body_available": True,
                    "prompt_messages": [{"role": "user", "content": "full assistant prompt"}],
                    "raw_response_body": "Historical assistant output",
                    "raw_body_purged_at": None,
                    "prompt_tokens": 100,
                    "completion_tokens": 20,
                    "cost_usd": "0.01",
                    "cost_source": "provider_reported",
                    "priced_model_id": "gemini/gemini-3.7-flash",
                    "pricing_catalog_version": "catalog-test-v1",
                },
                {
                    "session_id": "session-1",
                    "agent_type": "evaluator",
                    "model_id_called": "gemini/gemini-3.7-flash",
                    "model_id_served": "gemini/gemini-3.7-flash",
                    "prompt_body_available": True,
                    "prompt_messages": [{"role": "user", "content": "full evaluator prompt"}],
                    "raw_response_body": '{"score": 3}',
                    "raw_body_purged_at": None,
                    "prompt_tokens": 120,
                    "completion_tokens": 40,
                    "cost_usd": "0.02",
                    "cost_source": "provider_reported",
                    "priced_model_id": "gemini/gemini-3.7-flash",
                    "pricing_catalog_version": "catalog-test-v1",
                },
            ],
        },
    )
    derived_sha = _write_export(
        derived,
        kind="derived",
        run_id="run-1",
        rows={
            "scores": [{
                "session_id": "session-1", "scoring_protocol": "steps_v1", "overall_score": {"raw_0_1": 0.6},
                "dimension_scores": {"delegation": {"raw_0_1": 0.5}}, "scored_at": "2026-08-29T12:09:00+00:00",
            }]
        },
    )
    return raw, derived, raw_sha, derived_sha


def test_verified_export_fails_closed_on_archive_or_member_checksum(tmp_path: Path) -> None:
    raw, _derived, raw_sha, _derived_sha = _pair(tmp_path)
    verified = read_verified_export(raw, expected_archive_sha256=raw_sha, expected_kind="raw")
    assert verified.run_id == "run-1"
    assert len(verified.records["workspace_messages"]) == 4

    with pytest.raises(ExportValidationError, match="archive_checksum_mismatch"):
        read_verified_export(raw, expected_archive_sha256="0" * 64, expected_kind="raw")

    with pytest.warns(UserWarning, match="Duplicate name"):
        with ZipFile(raw, "a") as archive:
            archive.writestr("records/sessions.jsonl", "{}\n")
    with pytest.raises(
        ExportValidationError,
        match="duplicate_archive_member|member_checksum_mismatch",
    ):
        read_verified_export(raw, expected_kind="raw")


def test_verified_export_rejects_token_material_even_with_valid_checksums(tmp_path: Path) -> None:
    archive_path = tmp_path / "token.zip"
    archive_sha = _write_export(
        archive_path,
        kind="raw",
        run_id="run-token",
        rows={"sessions": [{"id": "session-1", "launch_token": "must-not-survive"}]},
    )

    with pytest.raises(ExportValidationError, match="token_scan_failed"):
        read_verified_export(
            archive_path,
            expected_archive_sha256=archive_sha,
            expected_kind="raw",
        )


def test_qualification_rejects_a_purged_qa_session(tmp_path: Path) -> None:
    raw, derived, _raw_sha, derived_sha = _pair(tmp_path)
    records = read_verified_export(raw, expected_kind="raw").records
    records["sessions"][0]["raw_content_purged_at"] = "2026-08-29T12:11:00+00:00"
    purged_raw = tmp_path / "purged-raw.zip"
    purged_sha = _write_export(
        purged_raw,
        kind="raw",
        run_id="run-1",
        rows=records,
    )

    with pytest.raises(ExportValidationError, match="qa_session_incomplete"):
        qualify_export_pair(
            purged_raw,
            derived,
            raw_archive_sha256=purged_sha,
            derived_archive_sha256=derived_sha,
            completed_at="2026-08-29T12:10:00+00:00",
        )


def test_download_cli_starts_from_the_operator_scoped_run_list(
    monkeypatch,
    tmp_path: Path,
) -> None:
    requested: list[tuple[str, str]] = []

    def stop_after_first_request(url: str, *, token: str):
        requested.append((url, token))
        raise RuntimeError("request_observed")

    monkeypatch.setattr(
        "scripts.download_agent_bundle_ab._request",
        stop_after_first_request,
    )
    monkeypatch.setattr(
        "scripts.download_agent_bundle_ab.getpass.getpass",
        lambda _prompt: "operator-token",
    )
    monkeypatch.setattr(
        "sys.argv",
        [
            "download_agent_bundle_ab.py",
            "--base-url",
            "https://internal.example",
            "--organization-id",
            "org_example-study-aug",
            "--output-root",
            str(tmp_path),
        ],
    )

    with pytest.raises(RuntimeError, match="request_observed"):
        download_main()

    assert requested == [
        (
            "https://internal.example/v1/operator/organizations/"
            "org_example-study-aug/assessment-runs",
            "operator-token",
        )
    ]


def test_packet_builder_freezes_exact_pre_turn_state_and_removes_assistant_rubric_and_identity(
    tmp_path: Path,
) -> None:
    raw, derived, raw_sha, derived_sha = _pair(tmp_path)
    pair = qualify_export_pair(
        raw,
        derived,
        raw_archive_sha256=raw_sha,
        derived_archive_sha256=derived_sha,
        completed_at="2026-08-29T12:10:00+00:00",
    )
    bundle = build_ab_packets(pair, source_sha="a" * 40)

    first = bundle.assistant_packets[0]
    assert first["schema"] == "agent_bundle_ab_packet_v1"
    assert first["turn_cutoff"]["request_message_id"] == "m1"
    assert [item["revision_id"] for item in first["workspace"]["revisions"]] == ["rev-1"]
    assert [event["stream_position"] for event in first["events"]] == [1, 2]
    serialized = json.dumps(first, sort_keys=True)
    assert "qa-aws-7" not in serialized
    assert "qa-participant@example.invalid" not in serialized
    assert "participant_email" not in serialized
    assert "secret_anchor" not in serialized
    assert "Historical assistant output" not in serialized
    assert "Future candidate revision" not in serialized
    assert (
        first["packet_hash"]
        == hashlib.sha256(
            json.dumps(
                {key: value for key, value in first.items() if key != "packet_hash"},
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode()
        ).hexdigest()
    )

    second = bundle.assistant_packets[1]
    assert [item["revision_id"] for item in second["workspace"]["revisions"]] == ["rev-2"]
    assert second["history"][-2:] == [
        {"role": "candidate", "body": "Draft the update from the source."},
        {"role": "assistant", "body": "Historical assistant output"},
    ]
    assert bundle.evaluator_packets[0]["instrument_snapshot"]["rubric"] == {"secret_anchor": "reviewer only"}
    assert bundle.historical_references[0]["assistant_output"] == "Historical assistant output"
    evaluator_reference = next(
        item for item in bundle.historical_references if item["case_id"].startswith("evaluator-")
    )
    assert evaluator_reference["evaluator_result"]["overall_score"] == {"raw_0_1": 0.6}
    assert "session_id" not in evaluator_reference["evaluator_result"]


def _turn_event(
    stream_position: int, event_type: str, payload: dict
) -> dict:
    return {
        "event_type": event_type,
        "stream_position": stream_position,
        "payload": payload,
    }


def test_assistant_turns_excludes_cancelled_turns_from_export() -> None:
    events = [
        _turn_event(
            1,
            "assistant_turn_started",
            {"request_message_id": "m1", "assistant_turn_id": "turn-1"},
        ),
        _turn_event(
            2,
            "assistant_turn_completed",
            {
                "request_message_id": "m1",
                "assistant_turn_id": "turn-1",
                "outcome_kind": "assistant_message",
                "assistant_message_id": "a1",
            },
        ),
        _turn_event(
            3,
            "assistant_turn_started",
            {"request_message_id": "m2", "assistant_turn_id": "turn-2"},
        ),
        _turn_event(
            4,
            "assistant_turn_cancelled",
            {
                "assistant_turn_id": "turn-2",
                "request_message_id": "m2",
                "cancelled_at": "2026-09-02T00:00:00+00:00",
                "stage": "endpoint",
            },
        ),
        _turn_event(5, "session_submitted", {}),
    ]

    turns = _assistant_turns(events, submission_position=5)

    assert [start["payload"]["assistant_turn_id"] for start, _ in turns] == [
        "turn-1"
    ]
    assert [terminal["event_type"] for _, terminal in turns] == [
        "assistant_turn_completed"
    ]


def test_assistant_turns_raises_missing_when_every_turn_was_cancelled() -> None:
    events = [
        _turn_event(
            1,
            "assistant_turn_started",
            {"request_message_id": "m1", "assistant_turn_id": "turn-1"},
        ),
        _turn_event(
            2,
            "assistant_turn_cancelled",
            {
                "assistant_turn_id": "turn-1",
                "request_message_id": "m1",
                "cancelled_at": "2026-09-02T00:00:00+00:00",
                "stage": "endpoint",
            },
        ),
        _turn_event(3, "session_submitted", {}),
    ]

    with pytest.raises(ExportValidationError) as exc:
        _assistant_turns(events, submission_position=3)

    assert "assistant_turn_missing" in str(exc.value)


def test_budget_ledger_reserves_priced_maximum_before_calls() -> None:
    ledger = BudgetLedger(hard_cap_usd="50.00")
    ledger.reserve(call_id="call-1", maximum_cost_usd="4.25")
    ledger.commit(call_id="call-1", actual_cost_usd="3.50")
    assert str(ledger.spent_usd) == "3.50"
    assert str(ledger.remaining_usd) == "46.50"

    with pytest.raises(BudgetExceededError, match="unpriced_call"):
        ledger.reserve(call_id="call-2", maximum_cost_usd=None)
    with pytest.raises(BudgetExceededError, match="hard_cap_exceeded"):
        ledger.reserve(call_id="call-3", maximum_cost_usd="46.51")


def test_budget_ledger_records_provider_cost_when_reservation_is_exceeded() -> None:
    ledger = BudgetLedger(hard_cap_usd="50.00")
    ledger.reserve(call_id="call-1", maximum_cost_usd="0.05")

    with pytest.raises(BudgetExceededError, match="actual_cost_exceeds_reservation"):
        ledger.commit(call_id="call-1", actual_cost_usd="0.07")

    assert ledger.spent_usd == Decimal("0.07")
    assert ledger.reserved_usd == Decimal("0")


def test_budget_ledger_accounts_for_prior_experiment_spend() -> None:
    ledger = BudgetLedger(hard_cap_usd="50.00", initial_spent_usd="6.25")

    assert ledger.spent_usd == Decimal("6.25")
    assert ledger.remaining_usd == Decimal("43.75")
    with pytest.raises(ValueError, match="initial_spend_exceeds_hard_cap"):
        BudgetLedger(hard_cap_usd="50.00", initial_spent_usd="50.01")


def test_pricing_preflight_requires_target_model_receipts_and_stays_under_cap(
    tmp_path: Path,
) -> None:
    raw, derived, raw_sha, derived_sha = _pair(tmp_path)
    pair = qualify_export_pair(
        raw,
        derived,
        raw_archive_sha256=raw_sha,
        derived_archive_sha256=derived_sha,
        completed_at="2026-08-29T12:10:00+00:00",
    )
    preflight = pricing_preflight(
        [pair],
        model_id="gemini/gemini-3.7-flash",
    )
    assert preflight["historical_call_count"] == 2
    assert preflight["projected_cost_usd"] == "0.4050"
    assert preflight["maximum_cost_per_call_usd"] == "0.0270"

    with pytest.raises(BudgetExceededError, match="target_model_pricing_unavailable"):
        pricing_preflight([pair], model_id="some-other-model")


def test_blind_mapping_is_stable_and_independent_per_case() -> None:
    first = stable_blind_mapping(experiment_id="exp-1", case_id="assistant-1")
    assert first == stable_blind_mapping(experiment_id="exp-1", case_id="assistant-1")
    mappings = {
        stable_blind_mapping(experiment_id="exp-1", case_id=f"assistant-{index}")["left"] for index in range(16)
    }
    assert mappings == {"arm_a", "arm_b"}
