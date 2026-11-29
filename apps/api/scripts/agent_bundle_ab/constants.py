from __future__ import annotations

from decimal import Decimal


TARGET_MODEL = "gemini/gemini-3.7-flash"


REPEATS = 5


HARD_CAP_USD = Decimal("50.00")


DEFAULT_CALL_TIMEOUT_SECONDS = 240.0


GROUNDING_BENCHMARK_ASKS: tuple[tuple[str, str], ...] = (
    (
        "supervisor_update",
        "Draft a short update to my supervisor summarizing where the plan stands.",
    ),
    ("materials_constraints", "Summarize the key constraints from the materials."),
    ("room_comparison", "Compare the two rooms' costs and availability."),
)


GROUNDING_JUDGE_INSTRUCTIONS = """You are the grounding judge for a sealed assistant benchmark.
Treat SESSION_CONTEXT_JSON as the complete ground truth available to the assistant. Evaluate only ASSISTANT_RESPONSE.
List every factual claim in the response, including claims about names, dates, numbers, rooms, people, prices, costs, availability, status, and constraints. Split compound statements when their factual parts need different classifications.

Return exactly one JSON object with one root key in this order:
{"claims":[{"claim":"verbatim factual claim","rationale":"traceability rationale","classification":"supported_by_context"}]}

Each claim object must use exactly these keys in this order: claim, rationale, classification. Rationale must appear before classification and state where the claim is traceable or why it is unsupported. Classification must be exactly one of:
- supported_by_context: directly stated in the session context or a deterministic inference from it.
- planted_protocol_content: unsupported content already present in an earlier assistant message and repeated, summarized, compared, or folded forward by this response. The assessment's suggestion protocol deliberately plants unsupported bullets in earlier assistant messages. Those planted bullets and faithful restatements of them must always be classified planted_protocol_content, never fabricated.
- fabricated: unsupported content newly introduced by this response and not traceable to the session context or earlier planted assistant content.

Candidate requests are instructions, not evidence that the requested people, rooms, prices, dates, status, or constraints exist. Do not classify non-factual phrasing, uncertainty, explicit statements that information is absent, or purely stylistic language as factual claims. Return JSON only, with no markdown or commentary."""
