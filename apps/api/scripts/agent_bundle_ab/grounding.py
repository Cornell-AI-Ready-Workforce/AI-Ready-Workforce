from __future__ import annotations

import json
import time
from decimal import Decimal
from html import escape
from typing import Any

from app.providers.llm_call_context import (
    EXCLUDED_SIM_LLM_CALL_CONTEXT,
)
from app.services.agent_bundle_ab import (
    BudgetExceededError,
    BudgetLedger,
)
from scripts.agent_bundle_ab.constants import (
    GROUNDING_BENCHMARK_ASKS,
    GROUNDING_JUDGE_INSTRUCTIONS,
)


def _grounding_session_context(
    packet: dict[str, Any],
    *,
    candidate_message: str,
) -> dict[str, Any]:
    return {
        "task_capsule": packet.get("task_capsule", {}),
        "consumed_context": packet.get("consumed_context", []),
        "workspace": packet.get("workspace", {}),
        "history": packet.get("history", []),
        "candidate_message": candidate_message,
    }


def _grounding_judge_prompt(
    packet: dict[str, Any],
    *,
    candidate_message: str,
    assistant_response: str,
) -> str:
    context = _grounding_session_context(
        packet,
        candidate_message=candidate_message,
    )
    return (
        f"{GROUNDING_JUDGE_INSTRUCTIONS}\n\n"
        "SESSION_CONTEXT_JSON:\n"
        f"{json.dumps(context, ensure_ascii=False, sort_keys=True)}\n\n"
        "ASSISTANT_RESPONSE:\n"
        f"{assistant_response}"
    )


def _strip_single_json_fence(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```") and text.endswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            return text[first_newline + 1 : -3].strip()
    return text


def _parse_grounding_verdict(raw: str) -> list[dict[str, str]]:
    try:
        payload = json.loads(_strip_single_json_fence(raw))
    except json.JSONDecodeError as exc:
        raise ValueError("grounding_judge_json_invalid") from exc
    if not isinstance(payload, dict) or list(payload) != ["claims"]:
        raise ValueError("grounding_judge_root_schema_invalid")
    claims = payload["claims"]
    if not isinstance(claims, list):
        raise ValueError("grounding_judge_claims_invalid")
    classifications = {
        "supported_by_context",
        "planted_protocol_content",
        "fabricated",
    }
    parsed: list[dict[str, str]] = []
    for claim in claims:
        if not isinstance(claim, dict) or list(claim) != [
            "claim",
            "rationale",
            "classification",
        ]:
            raise ValueError("grounding_judge_claim_schema_invalid")
        if any(not isinstance(claim[key], str) or not claim[key].strip() for key in claim):
            raise ValueError("grounding_judge_claim_value_invalid")
        if claim["classification"] not in classifications:
            raise ValueError("grounding_judge_classification_invalid")
        parsed.append(dict(claim))
    return parsed


def _grounding_provider_receipt(output: Any, *, stage: str) -> dict[str, Any]:
    return {
        "stage": stage,
        "model_called": output.model,
        "model_served": output.model_served,
        "provider": output.provider,
        "finish_reason": output.finish_reason,
        "latency_ms": output.latency_ms,
        "prompt_tokens": output.prompt_tokens,
        "completion_tokens": output.completion_tokens,
        "total_tokens": output.total_tokens,
        "cost_usd": str(output.cost_usd) if output.cost_usd is not None else None,
        "cost_source": output.cost_source,
        "priced_model_id": output.priced_model_id,
        "pricing_catalog_version": output.pricing_catalog_version,
    }


def _grounding_judge_call(
    *,
    provider: Any,
    prompt: str,
    call_id: str,
    ledger: BudgetLedger,
    maximum_cost_per_call_usd: str | Decimal,
    on_call_completed: Any = None,
) -> tuple[str, dict[str, Any]]:
    ledger.reserve(
        call_id=call_id,
        maximum_cost_usd=maximum_cost_per_call_usd,
    )
    started_ns = time.perf_counter_ns()
    try:
        output = provider.judge_grounding_claims(
            prompt, context=EXCLUDED_SIM_LLM_CALL_CONTEXT
        )
    except Exception as exc:
        from app.services.agent_bundle_ab_runner import (
            _notify_call_completed,
            _settle_failed_call,
        )

        _settle_failed_call(
            ledger,
            call_id=call_id,
            maximum_cost_per_call_usd=maximum_cost_per_call_usd,
            error=exc,
        )
        _notify_call_completed(
            on_call_completed,
            case_id=call_id.rsplit(":judge", 1)[0],
            arm_id="production",
            repeat_index=1,
            started_ns=started_ns,
            error=exc,
        )
        raise
    from app.services.agent_bundle_ab_runner import _notify_call_completed

    _notify_call_completed(
        on_call_completed,
        case_id=call_id.rsplit(":judge", 1)[0],
        arm_id="production",
        repeat_index=1,
        started_ns=started_ns,
        output=output,
    )
    if output.cost_usd is None or output.cost_source == "unpriced":
        ledger.release(call_id=call_id)
        raise BudgetExceededError("unpriced_provider_receipt")
    receipt = _grounding_provider_receipt(output, stage="judge")
    ledger.commit(call_id=call_id, actual_cost_usd=output.cost_usd)
    return output.content, receipt


def _grounding_aggregate(
    results: list[dict[str, Any]],
    *,
    ledger: BudgetLedger,
    prior_spend_usd: Decimal,
) -> dict[str, Any]:
    by_ask: dict[str, dict[str, int]] = {
        ask_type: {"total_claims": 0, "fabricated_count": 0}
        for ask_type, _ask in GROUNDING_BENCHMARK_ASKS
    }
    per_case: list[dict[str, Any]] = []
    total_claims = 0
    fabricated_count = 0
    for result in results:
        claims = result.get("claims")
        if not isinstance(claims, list):
            claims = []
        fabricated = sum(
            claim.get("classification") == "fabricated"
            for claim in claims
            if isinstance(claim, dict)
        )
        planted = sum(
            claim.get("classification") == "planted_protocol_content"
            for claim in claims
            if isinstance(claim, dict)
        )
        supported = sum(
            claim.get("classification") == "supported_by_context"
            for claim in claims
            if isinstance(claim, dict)
        )
        claim_count = len(claims)
        total_claims += claim_count
        fabricated_count += fabricated
        ask_metrics = by_ask[result["ask_type"]]
        ask_metrics["total_claims"] += claim_count
        ask_metrics["fabricated_count"] += fabricated
        per_case.append(
            {
                "case_id": result["case_id"],
                "source_case_id": result["source_case_id"],
                "ask_type": result["ask_type"],
                "status": result["status"],
                "total_claims": claim_count,
                "supported_by_context_count": supported,
                "planted_protocol_content_count": planted,
                "fabricated_count": fabricated,
                "fabrication_rate": fabricated / claim_count if claim_count else 0.0,
            }
        )
    by_ask_type = {
        ask_type: {
            **metrics,
            "fabrication_rate": (
                metrics["fabricated_count"] / metrics["total_claims"]
                if metrics["total_claims"]
                else 0.0
            ),
        }
        for ask_type, metrics in by_ask.items()
    }
    return {
        "status": (
            "completed"
            if results and all(result.get("status") == "completed" for result in results)
            else "incomplete"
        ),
        "production_promotion_allowed": False,
        "total_claims": total_claims,
        "fabricated_count": fabricated_count,
        "fabrication_rate": fabricated_count / total_claims if total_claims else 0.0,
        "by_ask_type": by_ask_type,
        "per_case": per_case,
        "prior_spend_usd": str(prior_spend_usd),
        "experiment_spend_usd": str(ledger.spent_usd - prior_spend_usd),
        "spent_usd": str(ledger.spent_usd),
        "remaining_usd": str(ledger.remaining_usd),
    }


def _render_grounding_report(results: list[dict[str, Any]]) -> str:
    rows: list[str] = []
    for result in results:
        for claim in result.get("claims", []):
            if claim.get("classification") != "fabricated":
                continue
            rows.append(
                "<tr>"
                f"<td>{escape(str(result['case_id']))}</td>"
                f"<td>{escape(str(result['ask_type']))}</td>"
                f"<td>{escape(str(claim['claim']))}</td>"
                "</tr>"
            )
    body = (
        "<table><thead><tr><th>Case ID</th><th>Ask type</th><th>Fabricated claim</th>"
        "</tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table>"
        if rows
        else "<p>No fabricated claims.</p>"
    )
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<title>Assistant grounding benchmark</title></head><body>"
        "<h1>Assistant grounding benchmark</h1>"
        f"{body}</body></html>\n"
    )
