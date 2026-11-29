from __future__ import annotations

import argparse
import os
from pathlib import Path
import getpass
import json
from datetime import datetime, timezone
from decimal import Decimal
from math import isfinite
from app.core.principal_context import (
    PrincipalContext,
    with_principal,
)
from app.services.agent_bundle_ab import (
    BudgetLedger,
    canonical_hash,
    stable_blind_mapping,
)
from scripts.agent_bundle_ab.constants import (
    DEFAULT_CALL_TIMEOUT_SECONDS,
    HARD_CAP_USD,
    REPEATS,
    TARGET_MODEL,
)
from scripts.agent_bundle_ab.files import (
    _append_jsonl,
    _progress_callback,
    _read_json,
    _read_jsonl,
    _write_jsonl,
    _write_report_artifacts,
)
from scripts.agent_bundle_ab.measurement import (
    _measurement_metrics,
)
from scripts.agent_bundle_ab.mode_assistant import (
    _run_assistant,
)
from scripts.agent_bundle_ab.mode_grounding import (
    _run_grounding,
)
from scripts.agent_bundle_ab.preflight import (
    _conservative_call_reservation,
    _grounding_benchmark_projection,
)
from scripts.agent_bundle_ab.reply_metrics import (
    _annotate_reply_metrics,
)
from scripts.agent_bundle_ab.reporting import (
    _aggregate,
    _case_rows,
    _per_call_rows,
    _report_cases,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run the frozen two-arm assistant replay and build the blind review."
    )
    parser.add_argument("input", type=Path, help="Directory created by download_agent_bundle_ab.py")
    parser.add_argument("--tenant-id", required=True)
    parser.add_argument(
        "--assistant-focused-smoke",
        action="store_true",
        help="Run the focused assistant experiments on three deterministic cases, one repeat per arm.",
    )
    parser.add_argument(
        "--assistant-grounding-benchmark",
        action="store_true",
        help="Measure production-assistant fabrication on three fixed non-protocol asks.",
    )
    parser.add_argument(
        "--prior-spend-usd",
        type=Decimal,
        default=Decimal("0"),
        help="Provider spend already charged to the shared $50 experiment cap.",
    )
    parser.add_argument(
        "--call-timeout-seconds",
        type=float,
        default=DEFAULT_CALL_TIMEOUT_SECONDS,
        help="Hard client timeout for each provider call (default: 240 seconds).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    mode_count = sum(
        bool(value)
        for value in (
            args.assistant_focused_smoke,
            args.assistant_grounding_benchmark,
        )
    )
    if mode_count > 1:
        raise SystemExit("choose one experiment mode")
    if args.prior_spend_usd < 0 or args.prior_spend_usd > HARD_CAP_USD:
        raise SystemExit("prior spend must be within the $50 hard cap")
    if not isfinite(args.call_timeout_seconds) or args.call_timeout_seconds <= 0:
        raise SystemExit("call timeout must be positive")
    selection = _read_json(args.input / "selection.json")
    if selection.get("target_model") != TARGET_MODEL:
        raise SystemExit("target model mismatch")
    pricing = selection.get("pricing_preflight")
    if not isinstance(pricing, dict):
        raise SystemExit("pricing preflight missing")
    projected = Decimal(str(pricing.get("projected_cost_usd")))
    if projected > HARD_CAP_USD:
        raise SystemExit("projected cost exceeds $50 hard cap")
    historical_maximum_call_cost = pricing.get("maximum_cost_per_call_usd")
    if historical_maximum_call_cost is None:
        raise SystemExit("priced call reservation missing")
    try:
        maximum_call_cost = _conservative_call_reservation(
            projected_cost_usd=projected,
            planned_call_count_estimate=int(
                pricing.get("planned_call_count_estimate") or 0
            ),
            historical_maximum_cost_usd=str(historical_maximum_call_cost),
            hard_cap_usd=HARD_CAP_USD,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc

    from app.services.agent_bundle_ab_runner import (
        build_pinned_litellm_replay_providers,
        run_assistant_experiment,
    )
    from app.services.session_executor import get_session_executor

    assistant_packets = _read_jsonl(args.input / "assistant_packets.jsonl")
    historical_references = _read_jsonl(args.input / "historical_references.jsonl")
    if not assistant_packets:
        raise SystemExit("assistant packets are required")
    grounding_only = args.assistant_grounding_benchmark
    grounding_projected_cost: Decimal | None = None
    if grounding_only:
        grounding_projected_cost = _grounding_benchmark_projection(
            case_count=len(assistant_packets),
            maximum_cost_per_call_usd=historical_maximum_call_cost,
            remaining_budget_usd=HARD_CAP_USD - args.prior_spend_usd,
        )
    shell_executor = get_session_executor()
    shell_executor.require_available()
    provider_token = getpass.getpass("LiteLLM API token: ")
    if not provider_token:
        raise SystemExit("provider token required")
    os.environ["AIW_LITELLM_API_KEY"] = provider_token

    principal = PrincipalContext(
        tenant_id=args.tenant_id,
        user_id="agent_bundle_ab_runner",
        actor_type="worker",
    )
    ledger = BudgetLedger(
        hard_cap_usd=HARD_CAP_USD,
        initial_spent_usd=args.prior_spend_usd,
    )
    with with_principal(principal):
        assistant_provider, evaluator_provider = build_pinned_litellm_replay_providers(
            model_id=TARGET_MODEL,
            assistant_reasoning_effort="medium",
            evaluator_reasoning_effort="high",
            max_retries=0,
            request_timeout_seconds=args.call_timeout_seconds,
        )
        on_call_completed = _progress_callback()
        if grounding_only:
            return _run_grounding(
                args=args,
                assistant_packets=assistant_packets,
                assistant_provider=assistant_provider,
                evaluator_provider=evaluator_provider,
                grounding_projected_cost=grounding_projected_cost,
                ledger=ledger,
                maximum_call_cost=maximum_call_cost,
                on_call_completed=on_call_completed,
                pricing=pricing,
                selection=selection,
                shell_executor=shell_executor,
            )
        if args.assistant_focused_smoke:
            return _run_assistant(
                args=args,
                assistant_packets=assistant_packets,
                assistant_provider=assistant_provider,
                ledger=ledger,
                maximum_call_cost=maximum_call_cost,
                on_call_completed=on_call_completed,
                selection=selection,
                shell_executor=shell_executor,
            )
        generated_at = datetime.now(timezone.utc).isoformat()
        experiment_id = f"agent-bundle-ab-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
        output = args.input / "results" / experiment_id
        output.mkdir(parents=True, exist_ok=False)
        on_result = lambda row: _append_jsonl(output / "results.jsonl", row)
        assistant_results = run_assistant_experiment(
            assistant_packets,
            provider=assistant_provider,
            repeats=REPEATS,
            ledger=ledger,
            maximum_cost_per_call_usd=str(maximum_call_cost),
            shell_executor=shell_executor,
            on_result=on_result,
            on_call_completed=on_call_completed,
        )
    results = _annotate_reply_metrics(assistant_results, assistant_packets)
    calls = _per_call_rows(results)
    cases = _case_rows(results)
    aggregates = _aggregate(results, ledger)
    measurement_metrics = _measurement_metrics(results)
    aggregates["measurement_metrics"] = measurement_metrics
    manifest = {
        "schema": "agent_bundle_ab_manifest_v1",
        "experiment_id": experiment_id,
        "generated_at": generated_at,
        "source_sha": selection.get("source_sha"),
        "source_selection_hash": selection.get("selection_hash"),
        "model": {
            "called": TARGET_MODEL,
            "assistant_reasoning_effort": "medium",
            "retries": 0,
        },
        "repeats": REPEATS,
        "pricing_preflight": pricing,
        "hard_cap_usd": str(HARD_CAP_USD),
        "packet_hashes": sorted(str(packet["packet_hash"]) for packet in assistant_packets),
        "prompt_hashes": sorted({str(row["prompt_hash"]) for row in results if row.get("prompt_hash")}),
        "tool_manifest_hashes": sorted(
            {str(row["tool_manifest_hash"]) for row in results if row.get("tool_manifest_hash")}
        ),
        "context_manifest_hashes": sorted(
            {str(row["context_manifest_hash"]) for row in results if row.get("context_manifest_hash")}
        ),
        "result_hashes": sorted(str(row["result_hash"]) for row in results if row.get("result_hash")),
        "arms": {
            "arm_a": {"label": "Current production bundle", "prompt_version": "a_current"},
            "arm_b": {"label": "Layered evidence-first bundle", "prompt_version": "b_evidence_first"},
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
        for packet in assistant_packets
    }
    report_cases = _report_cases(
        assistant_packets,
        results,
        historical_references,
    )
    (output / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    _write_jsonl(output / "per_call.jsonl", calls)
    _write_jsonl(output / "per_case.jsonl", cases)
    _write_jsonl(output / "results.jsonl", results)
    (output / "aggregate_metrics.json").write_text(
        json.dumps(aggregates, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    _write_report_artifacts(
        output,
        manifest=manifest,
        report_cases=report_cases,
        blind_mapping=blind_mapping,
    )
    print(output)
    return 0 if all(row.get("status") == "completed" for row in results) else 2
