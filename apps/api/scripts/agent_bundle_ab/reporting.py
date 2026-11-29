from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from app.services.agent_bundle_ab import (
    BudgetLedger,
    canonical_hash,
)
from scripts.agent_bundle_ab.reply_metrics import (
    _receipt_metrics,
)


def _per_call_rows(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for result in results:
        receipts = result.get("call_receipts")
        if not isinstance(receipts, list):
            continue
        for receipt in receipts:
            if isinstance(receipt, dict):
                rows.append(
                    {
                        "case_id": result["case_id"],
                        "case_kind": result["case_kind"],
                        "arm_id": result["arm_id"],
                        "repeat_index": result["repeat_index"],
                        **receipt,
                    }
                )
    return rows


def _case_rows(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for result in results:
        grouped[(result["case_id"], result["case_kind"], result["arm_id"])].append(result)
    return [
        {
            "case_id": case_id,
            "case_kind": case_kind,
            "arm_id": arm_id,
            "repeat_count": len(repeats),
            "completed_count": sum(row.get("status") == "completed" for row in repeats),
            "statuses": [row.get("status") for row in repeats],
            "result_hashes": [row.get("result_hash") for row in repeats if row.get("result_hash")],
            "case_result_hash": canonical_hash(repeats),
        }
        for (case_id, case_kind, arm_id), repeats in sorted(grouped.items())
    ]


def _report_cases(
    packets: list[dict[str, Any]],
    results: list[dict[str, Any]],
    references: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    result_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for result in results:
        result_groups[(result["case_id"], result["arm_id"])].append(result)
    refs = {str(row.get("case_id")): row for row in references}
    cases: list[dict[str, Any]] = []
    for packet in packets:
        case_id = str(packet["case_id"])
        arms: dict[str, Any] = {}
        for arm_id in ("arm_a", "arm_b"):
            repeats: list[dict[str, Any]] = []
            for result in result_groups.get((case_id, arm_id), []):
                metrics = _receipt_metrics(result)
                repeats.append(
                    {
                        "repeat_index": result["repeat_index"],
                        "status": result["status"],
                        "output": result.get("output"),
                        **metrics,
                        "tool_invocations": result.get("tool_receipts", []),
                        "change_sets": result.get("change_sets", []),
                        "artifact_previews": result.get("artifact_previews", []),
                        "tool_names": result.get("tool_names", []),
                        "prompt_char_count": result.get("prompt_char_count"),
                        "error_code": result.get("error_code"),
                        **{
                            key: result[key]
                            for key in (
                                "response_word_count",
                                "sentence_count",
                                "mean_sentence_words",
                                "flesch_kincaid_grade",
                                "budget_class",
                                "budget_compliant",
                            )
                            if key in result
                        },
                    }
                )
            arms[arm_id] = {"repeats": repeats}
        historical = refs.get(case_id)
        historical_outputs: list[dict[str, Any]] = []
        if historical and historical.get("assistant_output"):
            historical_outputs.append(
                {
                    "label": "Historical production assistant output",
                    "output": historical["assistant_output"],
                }
            )
        cases.append(
            {
                "case_id": case_id,
                "case_kind": packet["case_kind"],
                "title": f"{str(packet['case_kind']).title()} case {case_id[-6:]}",
                "request": packet.get("request"),
                "historical_outputs": historical_outputs,
                "arms": arms,
            }
        )
    return cases


def _aggregate(results: list[dict[str, Any]], ledger: BudgetLedger) -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for result in results:
        groups[f"{result['case_kind']}:{result['arm_id']}"].append(result)
    return {
        "status": "review_pending",
        "production_promotion_allowed": False,
        "spent_usd": str(ledger.spent_usd),
        "remaining_usd": str(ledger.remaining_usd),
        "groups": {
            key: {
                "repeat_count": len(rows),
                "completed_count": sum(row.get("status") == "completed" for row in rows),
                "incomplete_count": sum(row.get("status") != "completed" for row in rows),
                "cost_usd": str(sum((Decimal(_receipt_metrics(row)["cost_usd"]) for row in rows), Decimal("0"))),
            }
            for key, rows in sorted(groups.items())
        },
        "advancement": {
            "status": "pending_blind_review",
            "required_assistant_preference_rate": 0.60,
            "tie_weight": 0.5,
            "next_stage_only": "sealed_12_plus_packet_holdout",
        },
    }
