from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from app.services.agent_bundle_ab import (
    canonical_hash,
)
from app.services.candidate_workspace_turn.prompt import (
    _assistant_chat_budget,
    _assistant_word_count,
)


def _receipt_metrics(result: dict[str, Any]) -> dict[str, Any]:
    receipts = result.get("call_receipts")
    if not isinstance(receipts, list):
        receipts = []
    return {
        "latency_ms": sum(int(row.get("latency_ms") or 0) for row in receipts if isinstance(row, dict)),
        "prompt_tokens": sum(int(row.get("prompt_tokens") or 0) for row in receipts if isinstance(row, dict)),
        "completion_tokens": sum(int(row.get("completion_tokens") or 0) for row in receipts if isinstance(row, dict)),
        "total_tokens": sum(int(row.get("total_tokens") or 0) for row in receipts if isinstance(row, dict)),
        "cost_usd": str(
            sum(
                (Decimal(str(row.get("cost_usd"))) for row in receipts if isinstance(row, dict)),
                Decimal("0"),
            )
        ),
    }


def _sentence_count(text: str) -> int:
    sentences = [part for part in re.split(r"[.!?]+(?:\s+|$)", text.strip()) if _assistant_word_count(part)]
    return len(sentences) or (1 if _assistant_word_count(text) else 0)


def _syllable_count(word: str) -> int:
    normalized = re.sub(r"[^a-z]", "", word.lower())
    if not normalized:
        return 0
    count = len(re.findall(r"[aeiouy]+", normalized))
    if normalized.endswith("e") and not normalized.endswith(("le", "ye")) and count > 1:
        count -= 1
    return max(count, 1)


def _reply_metrics(text: str, *, request: str) -> dict[str, Any]:
    words = re.findall(r"\b[\w’'-]+\b", text)
    word_count = _assistant_word_count(text)
    sentence_count = _sentence_count(text)
    syllables = sum(_syllable_count(word) for word in words)
    mean_sentence_words = word_count / sentence_count if sentence_count else 0.0
    grade = (
        0.39 * mean_sentence_words + 11.8 * (syllables / word_count) - 15.59
        if word_count and sentence_count
        else 0.0
    )
    budget = _assistant_chat_budget(request)
    return {
        "response_word_count": word_count,
        "sentence_count": sentence_count,
        "mean_sentence_words": round(mean_sentence_words, 6),
        "flesch_kincaid_grade": round(grade, 6),
        "budget_class": budget.request_class,
        "budget_compliant": budget.max_words is not None and word_count <= budget.max_words,
    }


def _result_reply_text(result: dict[str, Any]) -> str | None:
    output = result.get("output")
    if isinstance(output, str):
        return output
    return None


def _annotate_reply_metrics(
    results: list[dict[str, Any]],
    packets: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    packets_by_case = {str(packet.get("case_id") or ""): packet for packet in packets}
    annotated: list[dict[str, Any]] = []
    for source in results:
        result = dict(source)
        packet = packets_by_case.get(str(result.get("case_id") or ""), {})
        if result.get("case_kind") == "assistant":
            text = _result_reply_text(result)
            if text is not None:
                snapshot = packet.get("instrument_snapshot")
                task_prompt = snapshot.get("task_prompt") if isinstance(snapshot, dict) else None
                request = packet.get("request") or task_prompt or ""
                result.update(_reply_metrics(text, request=str(request)))
        if "result_hash" in result:
            result.pop("result_hash")
            result["result_hash"] = canonical_hash(result)
        annotated.append(result)
    return annotated
