from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from app.services.agent_bundle_ab import (
    canonical_hash,
    stable_blind_mapping,
)
from app.services.agent_bundle_ab_runner import (
    FOCUSED_ASSISTANT_EXPERIMENTS,
    focused_assistant_smoke_gate,
    run_focused_assistant_experiment,
    select_focused_assistant_packets,
)
from scripts.agent_bundle_ab.constants import (
    HARD_CAP_USD,
    TARGET_MODEL,
)
from scripts.agent_bundle_ab.files import (
    _append_jsonl,
    _write_jsonl,
    _write_report_artifacts,
)
from scripts.agent_bundle_ab.measurement import (
    _measurement_metrics,
)
from scripts.agent_bundle_ab.reply_metrics import (
    _annotate_reply_metrics,
)
from scripts.agent_bundle_ab.reporting import (
    _case_rows,
    _per_call_rows,
    _report_cases,
)


def _run_assistant(
    *,
    args,
    assistant_packets,
    assistant_provider,
    ledger,
    maximum_call_cost,
    on_call_completed,
    selection,
    shell_executor,
):
    selected_packets = select_focused_assistant_packets(
        assistant_packets,
        count=3,
        model_id=TARGET_MODEL,
    )
    focused_results: list[dict[str, Any]] = []
    generated_at = datetime.now(timezone.utc).isoformat()
    experiment_id = f"agent-bundle-assistant-focused-smoke-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    output = args.input / "results" / experiment_id
    output.mkdir(parents=True, exist_ok=False)
    for focused_experiment_id in FOCUSED_ASSISTANT_EXPERIMENTS:
        focused_results.extend(
            run_focused_assistant_experiment(
                selected_packets,
                experiment_id=focused_experiment_id,
                provider=assistant_provider,
                repeats=1,
                ledger=ledger,
                maximum_cost_per_call_usd=str(maximum_call_cost),
                shell_executor=shell_executor,
                on_result=lambda row: _append_jsonl(output / "results.jsonl", row),
                on_call_completed=on_call_completed,
            )
        )
    focused_results = _annotate_reply_metrics(
        focused_results,
        selected_packets,
    )
    measurement_metrics = _measurement_metrics(focused_results)
    gate = focused_assistant_smoke_gate(focused_results)
    focused_report_packets: list[dict[str, Any]] = []
    report_results: list[dict[str, Any]] = []
    experiment_titles = {
        "lean_context": "Lean context only",
        "concise_response": "Concise response only",
        "minimum_tools": "Minimum tools only",
        "voice_structure": "Voice structure only",
    }
    selected_by_id = {str(packet["case_id"]): packet for packet in selected_packets}
    for focused_experiment_id in FOCUSED_ASSISTANT_EXPERIMENTS:
        for source_case_id, packet in selected_by_id.items():
            report_case_id = f"{focused_experiment_id}--{source_case_id}"
            focused_report_packets.append(
                {
                    **packet,
                    "case_id": report_case_id,
                    "request": packet.get("request"),
                    "case_kind": "assistant",
                }
            )
            for result in focused_results:
                if (
                    result.get("assistant_experiment_id") == focused_experiment_id
                    and result.get("case_id") == source_case_id
                ):
                    report_results.append({**result, "case_id": report_case_id})
    manifest = {
        "schema": "agent_bundle_ab_manifest_v1",
        "experiment_id": experiment_id,
        "title": "Focused assistant utility smoke",
        "generated_at": generated_at,
        "source_sha": selection.get("source_sha"),
        "source_selection_hash": selection.get("selection_hash"),
        "model": {
            "called": TARGET_MODEL,
            "assistant_reasoning_effort": "medium",
            "retries": 0,
        },
        "stage": "smoke",
        "repeats": 1,
        "assistant_experiments": list(FOCUSED_ASSISTANT_EXPERIMENTS),
        "smoke_gate": gate,
        "hard_cap_usd": str(HARD_CAP_USD),
        "spent_usd": str(ledger.spent_usd),
        "packet_hashes": sorted(str(packet["packet_hash"]) for packet in selected_packets),
        "result_hashes": sorted(str(row["result_hash"]) for row in focused_results if row.get("result_hash")),
        "arms": {
            "arm_a": {"label": "Current production component"},
            "arm_b": {"label": "Named focused treatment"},
        },
        "production_promotion_allowed": False,
        "measurement_metrics": measurement_metrics,
    }
    manifest["manifest_hash"] = canonical_hash(manifest)
    blind_mapping = {
        packet["case_id"]: stable_blind_mapping(
            experiment_id=experiment_id,
            case_id=packet["case_id"],
        )
        for packet in focused_report_packets
    }
    report_cases = _report_cases(focused_report_packets, report_results, [])
    for report_case in report_cases:
        report_experiment_id = str(report_case["case_id"]).split("--", 1)[0]
        report_case["title"] = experiment_titles[report_experiment_id]
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    _write_jsonl(output / "results.jsonl", focused_results)
    _write_jsonl(output / "per_call.jsonl", _per_call_rows(focused_results))
    _write_jsonl(output / "per_case.jsonl", _case_rows(report_results))
    (output / "aggregate_metrics.json").write_text(
        json.dumps(
            {
                "status": gate["status"],
                "smoke_gate": gate,
                "spent_usd": str(ledger.spent_usd),
                "measurement_metrics": measurement_metrics,
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    _write_report_artifacts(
        output,
        manifest=manifest,
        report_cases=report_cases,
        blind_mapping=blind_mapping,
    )
    print(output)
    return 0 if gate["status"] == "passed" else 2
