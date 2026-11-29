from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any
from app.services.agent_bundle_ab import (
    canonical_hash,
)
from app.services.agent_bundle_ab_runner import (
    run_production_assistant_grounding_response,
)
from scripts.agent_bundle_ab.constants import (
    GROUNDING_BENCHMARK_ASKS,
    HARD_CAP_USD,
    TARGET_MODEL,
)
from scripts.agent_bundle_ab.files import (
    _append_jsonl,
    _write_jsonl,
)
from scripts.agent_bundle_ab.grounding import (
    _grounding_aggregate,
    _grounding_judge_call,
    _grounding_judge_prompt,
    _parse_grounding_verdict,
    _render_grounding_report,
)
from scripts.agent_bundle_ab.reporting import (
    _per_call_rows,
)


def _run_grounding(
    *,
    args,
    assistant_packets,
    assistant_provider,
    evaluator_provider,
    grounding_projected_cost,
    ledger,
    maximum_call_cost,
    on_call_completed,
    pricing,
    selection,
    shell_executor,
):
    grounding_results: list[dict[str, Any]] = []
    generated_at = datetime.now(timezone.utc).isoformat()
    experiment_id = f"agent-bundle-grounding-benchmark-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    output = args.input / "results" / experiment_id
    output.mkdir(parents=True, exist_ok=False)
    for packet in assistant_packets:
        source_case_id = str(packet["case_id"])
        for ask_type, ask in GROUNDING_BENCHMARK_ASKS:
            case_id = f"{source_case_id}:{ask_type}"
            benchmark_packet = {
                **packet,
                "case_id": case_id,
                "request": ask,
            }
            assistant_result = run_production_assistant_grounding_response(
                benchmark_packet,
                provider=assistant_provider,
                ledger=ledger,
                maximum_cost_per_call_usd=str(maximum_call_cost),
                shell_executor=shell_executor,
                on_call_completed=on_call_completed,
            )
            receipts = [
                {"stage": "assistant", **receipt}
                for receipt in assistant_result.get("call_receipts", [])
                if isinstance(receipt, dict)
            ]
            result: dict[str, Any] = {
                "case_id": case_id,
                "source_case_id": source_case_id,
                "source_packet_hash": packet.get("packet_hash"),
                "case_kind": "assistant_grounding",
                "ask_type": ask_type,
                "ask": ask,
                "arm_id": "production",
                "repeat_index": 1,
                "assistant_status": assistant_result.get("status"),
                "response": assistant_result.get("output"),
                "claims": [],
                "call_receipts": receipts,
                "tool_receipts": assistant_result.get("tool_receipts", []),
            }
            if assistant_result.get("status") != "completed" or not isinstance(assistant_result.get("output"), str):
                result["status"] = "incomplete_assistant"
                result["error_code"] = assistant_result.get("error_code")
            else:
                judge_prompt = _grounding_judge_prompt(
                    packet,
                    candidate_message=ask,
                    assistant_response=assistant_result["output"],
                )
                judge_receipt: dict[str, Any] | None = None
                try:
                    raw_verdict, judge_receipt = _grounding_judge_call(
                        provider=evaluator_provider,
                        prompt=judge_prompt,
                        call_id=f"{case_id}:judge",
                        ledger=ledger,
                        maximum_cost_per_call_usd=str(maximum_call_cost),
                        on_call_completed=on_call_completed,
                    )
                    result["call_receipts"].append(judge_receipt)
                    result["claims"] = _parse_grounding_verdict(raw_verdict)
                    result["judge_prompt_hash"] = canonical_hash(judge_prompt)
                    result["status"] = "completed"
                except Exception as exc:
                    if judge_receipt is not None and judge_receipt not in result["call_receipts"]:
                        result["call_receipts"].append(judge_receipt)
                    result["status"] = "incomplete_judge"
                    result["error"] = type(exc).__name__
                    result["error_code"] = str(exc)[:200]
            result["result_hash"] = canonical_hash(result)
            grounding_results.append(result)
            _append_jsonl(output / "results.jsonl", result)

    aggregate = _grounding_aggregate(
        grounding_results,
        ledger=ledger,
        prior_spend_usd=args.prior_spend_usd,
    )
    manifest = {
        "schema": "agent_bundle_grounding_benchmark_manifest_v1",
        "experiment_id": experiment_id,
        "title": "Assistant grounding and fabrication benchmark",
        "generated_at": generated_at,
        "source_sha": selection.get("source_sha"),
        "source_selection_hash": selection.get("selection_hash"),
        "stage": "grounding_benchmark",
        "single_arm": True,
        "repeats": 1,
        "asks": [{"ask_type": ask_type, "candidate_message": ask} for ask_type, ask in GROUNDING_BENCHMARK_ASKS],
        "model": {
            "called": TARGET_MODEL,
            "assistant_reasoning_effort": "medium",
            "evaluator_reasoning_effort": "high",
            "retries": 0,
        },
        "arms": {"production": {"label": "Current production assistant component"}},
        "production_promotion_allowed": False,
        "status": aggregate["status"],
        "hard_cap_usd": str(HARD_CAP_USD),
        "prior_spend_usd": str(args.prior_spend_usd),
        "experiment_spend_usd": str(ledger.spent_usd - args.prior_spend_usd),
        "spent_usd": str(ledger.spent_usd),
        "remaining_usd": str(ledger.remaining_usd),
        "projected_maximum_cost_usd": str(grounding_projected_cost),
        "pricing_preflight": pricing,
        "packet_hashes": sorted(str(packet["packet_hash"]) for packet in assistant_packets),
        "result_hashes": sorted(str(result["result_hash"]) for result in grounding_results),
    }
    manifest["manifest_hash"] = canonical_hash(manifest)
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    _write_jsonl(output / "results.jsonl", grounding_results)
    _write_jsonl(output / "per_call.jsonl", _per_call_rows(grounding_results))
    (output / "aggregate_metrics.json").write_text(
        json.dumps(aggregate, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (output / "report.html").write_text(
        _render_grounding_report(grounding_results),
        encoding="utf-8",
    )
    print(output)
    return 0 if aggregate["status"] == "completed" else 2
