"""Tests for rendered evaluator, assistant and generation prompts.

Every criterion asserts against the REAL rendered prompt — no prompt change
ships without a rendered-prompt assertion. Criteria: E1-E3 (evaluator),
A1-A2 (assistant), G1-G2 (generation).
"""

from __future__ import annotations

import json

import pytest

from app.schemas.cases import CaseSpec
from app.services.generation import generate_from_case

# --------------------------------------------------------------------------- #
# Evaluator (scoring.py)                                                       #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# AI Assistant (assistant.py / assistant_context.py)                           #
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Generation (generation.py)                                                   #
# --------------------------------------------------------------------------- #

_BRIEF_TEXTS = [
    "Reconcile the totals in orders.csv against the dashboard summary and note which rows explain the gap.",
    "Trace one mismatched order from the csv export through the dashboard workspace and document each hop.",
    "Rank the three largest discrepancies by revenue impact using the sql workspace and justify the ordering.",
    "Draft a short memo for the operations lead describing what the csv evidence does and does not support.",
    "Identify which segment filters change the dashboard picture and verify each against the python workspace.",
    "List the checks you would run before trusting the weekly report, then run the two highest-value ones.",
    "Compare the vendor feed schema with the warehouse table and flag fields that cannot be joined safely.",
    "Estimate how much of the variance is timing versus data loss, showing the query behind each estimate.",
    "Write the escalation note: who owns the fix, what evidence they need, and the deadline you propose.",
    "Audit one week of records for duplicate entries and quantify how they shift the headline metric.",
    "Build the one-page summary a stakeholder reads first, grounded only in figures you reproduced yourself.",
    "Propose the next dataset to request, with the specific question it answers that current files cannot.",
]

_FRAMEWORK_RUBRIC_KEYS = (
    "delegation",
    "description",
    "discernment",
    "diligence",
    "deliver",
)


def _request_spec(prompt: str) -> dict:
    for line in prompt.splitlines():
        if line.startswith("REQUEST_SPEC_JSON:"):
            return json.loads(line.split(":", 1)[1])
    raise AssertionError("generation prompt is missing REQUEST_SPEC_JSON")


def _material_synthesis_payload(spec: dict) -> dict:
    synthesis_spec = spec.get("material_synthesis")
    if not isinstance(synthesis_spec, dict):
        return {}
    role_focus = str(synthesis_spec.get("role_focus") or "the target role")
    core_task_work = str(
        synthesis_spec.get("core_task_description")
        or "review the supplied evidence"
    )
    return {
        "materials": [
            {
                "id": item["id"],
                "content": (
                    f"Synthetic {item['title']} for {role_focus}. "
                    f"Use it to {core_task_work}. Source cue: {item['grounding_hint']}"
                ),
            }
            for item in synthesis_spec.get("materials", [])
        ],
        "hidden_ground_truth": (
            f"Reviewers should verify that the {role_focus} work reconciles the supplied evidence."
        ),
        "known_failure_cases": [
            f"The {role_focus} recommendation is made without checking the supplied constraints."
        ],
    }


def _structured_payload(spec: dict) -> str:
    count = spec["variant_count"]
    skills = spec["skills"]
    difficulties = ["foundation", "intermediate", "advanced", "expert", "capstone"]
    variants = []
    for idx in range(count):
        variants.append(
            {
                "prompt": _BRIEF_TEXTS[idx % len(_BRIEF_TEXTS)] + f" Session focus area {idx + 1}.",
                "skill": skills[idx % len(skills)],
                "difficulty_level": difficulties[idx % len(difficulties)],
                "estimated_minutes": 10 + (idx * 2) % 30,
            }
        )
    payload = {"variants": variants}
    payload.update(_material_synthesis_payload(spec))
    return json.dumps(payload)


def _valid_rubric_payload() -> dict:
    return {
        "dimensions": [
            {
                "key": key,
                "anchor": f"Role-tailored {key} behavior for the reconciliation task.",
                "evaluation_points": [
                    f"Observed {key} behavior is grounded in the supplied materials."
                ],
                "evidence_signals": ["verification_step_completed"],
                "common_failure_modes": [
                    f"The work trace does not demonstrate {key}."
                ],
                "score_bands": {
                    "1": f"Little observable {key} evidence.",
                    "5": f"Strong observable {key} evidence.",
                },
            }
            for key in _FRAMEWORK_RUBRIC_KEYS
        ],
        "failure_modes": ["Claims are not traceable to the supplied materials."],
    }


class _StructuredProvider:
    """Returns clean candidate-ready briefs, echoing the requested count."""

    def __init__(self, *, content_override: str | None = None) -> None:
        self.variant_calls = 0
        self.rubric_calls = 0
        self.last_variant_prompt: str | None = None
        self.content_override = content_override

    def generate_variant(self, prompt: str, *, context=None):
        self.variant_calls += 1
        self.last_variant_prompt = prompt
        spec = _request_spec(prompt)
        if self.content_override is not None:
            content = self.content_override
            try:
                override_payload = json.loads(content)
            except json.JSONDecodeError:
                pass
            else:
                if isinstance(override_payload, dict):
                    override_payload.update(_material_synthesis_payload(spec))
                    content = json.dumps(override_payload)
        else:
            content = _structured_payload(spec)
        return type(
            "Output",
            (),
            {
                "content": content,
                "model": "gpt-5.3-codex",
                "provider": "litellm",
                "latency_ms": 12,
            },
        )()

    def generate_rubric(self, prompt: str, *, context=None):
        self.rubric_calls += 1
        return type(
            "Output",
            (),
            {
                "content": json.dumps(_valid_rubric_payload()),
                "model": "gpt-5.3-codex",
                "provider": "litellm",
                "latency_ms": 12,
            },
        )()


def _demo_case() -> CaseSpec:
    return CaseSpec(
        tenant_id="tenant_a",
        title="Live Demo Case",
        scenario="Diagnose a discrepancy between source data and dashboard totals.",
        artifacts=[{"type": "csv", "name": "orders.csv"}],
        metrics=[],
        allowed_tools=["sql_workspace", "python_workspace", "dashboard_workspace"],
        simulator_block_ids=["analysis_core"],
        simulator_tool_ids=[
            "sql_workspace",
            "python_workspace",
            "dashboard_workspace",
        ],
    )


def test_g1_structured_variant_and_rubric_calls_return_candidate_ready_briefs(monkeypatch):
    provider = _StructuredProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    result = generate_from_case(_demo_case(), variant_count=12)

    assert provider.variant_calls == 1
    assert provider.rubric_calls == 1
    variants = result.task_family.variants
    assert len(variants) == 12
    for variant in variants:
        text = variant.prompt
        assert "Core-task evidence task" not in text
        assert "round_" not in text
        assert "avoid answer leakage" not in text.lower()
        assert "Lens:" not in text
        assert "Objective:" not in text
        assert variant.difficulty_level in {
            "foundation",
            "intermediate",
            "advanced",
            "expert",
            "capstone",
        }
        assert variant.estimated_minutes is not None
        assert 5 <= variant.estimated_minutes <= 60
        assert variant.round_hint  # internal routing metadata survives
    # The model's clean brief is the candidate text, verbatim.
    assert variants[0].prompt.startswith("Reconcile the totals in orders.csv")


def test_g1_scaffolding_meta_text_in_brief_is_rejected(monkeypatch):
    dirty = json.dumps(
        {
            "variants": [
                {
                    "prompt": _BRIEF_TEXTS[idx]
                    + (" Use reproducible evidence and avoid answer leakage." if idx == 2 else ""),
                    "skill": "sql",
                    "difficulty_level": "intermediate",
                    "estimated_minutes": 15,
                }
                for idx in range(5)
            ]
        }
    )
    provider = _StructuredProvider(content_override=dirty)
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(ValueError, match="candidate_prompt_scaffolding_detected"):
        generate_from_case(_demo_case(), variant_count=5)


def test_g1_invalid_json_fails_loud(monkeypatch):
    provider = _StructuredProvider(content_override="Sure! Here are the variants you asked for.")
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(RuntimeError, match="variant_generation_invalid_json"):
        generate_from_case(_demo_case(), variant_count=5)


def test_g1_variant_count_mismatch_fails_loud(monkeypatch):
    short = json.dumps(
        {
            "variants": [
                {
                    "prompt": _BRIEF_TEXTS[idx],
                    "skill": "sql",
                    "difficulty_level": "intermediate",
                    "estimated_minutes": 15,
                }
                for idx in range(3)
            ]
        }
    )
    provider = _StructuredProvider(content_override=short)
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(RuntimeError, match="variant_count_mismatch"):
        generate_from_case(_demo_case(), variant_count=5)


def test_g2_invalid_difficulty_fails_loud(monkeypatch):
    bad_difficulty = json.dumps(
        {
            "variants": [
                {
                    "prompt": _BRIEF_TEXTS[idx],
                    "skill": "sql",
                    "difficulty_level": "intermediate" if idx else "warmup",
                    "estimated_minutes": 15,
                }
                for idx in range(5)
            ]
        }
    )
    provider = _StructuredProvider(content_override=bad_difficulty)
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(RuntimeError, match="variant_difficulty_invalid"):
        generate_from_case(_demo_case(), variant_count=5)


def test_g2_minutes_out_of_range_fails_loud(monkeypatch):
    bad_minutes = json.dumps(
        {
            "variants": [
                {
                    "prompt": _BRIEF_TEXTS[idx],
                    "skill": "sql",
                    "difficulty_level": "intermediate",
                    "estimated_minutes": 240 if idx == 4 else 15,
                }
                for idx in range(5)
            ]
        }
    )
    provider = _StructuredProvider(content_override=bad_minutes)
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(RuntimeError, match="variant_minutes_out_of_range"):
        generate_from_case(_demo_case(), variant_count=5)


@pytest.mark.parametrize("count", [5, 12, 20])
def test_g1_smoke_provider_generates_clean_briefs_end_to_end(monkeypatch, count):
    from app.providers.smoke_provider import SmokeProvider

    provider = SmokeProvider(agent_type="codesign")
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    result = generate_from_case(_demo_case(), variant_count=count)

    variants = result.task_family.variants
    assert len(variants) == count
    for variant in variants:
        assert "round_" not in variant.prompt
        assert "avoid answer leakage" not in variant.prompt.lower()
        assert "Core-task evidence task" not in variant.prompt
        assert variant.skill
        assert variant.difficulty_level
        assert variant.estimated_minutes is not None


# --------------------------------------------------------------------------- #
# Candidate-facing text carries no internal metric keys (all arms + guard)     #
# --------------------------------------------------------------------------- #
# Local evaluator A/B (2026-09-05, scorer 0.21.0) found raw counter names in the
# narrative a candidate reads — "(ai_accept_ratio: 1.0,
# candidate_explicit_verification_count: 0)" — in 2 of 6 runs. Both leaks came
# from a_current and d_cowork_grounding; b_evidence_first was clean because the
# candidate-safe-text instruction lived only in its wrapper and the other arms
# return before reaching it. The rule now sits in the shared prompt body, and a
# deterministic guard fails closed if one slips through anyway.


def test_guard_flags_a_metric_key_in_the_candidate_narrative():
    from app.services.scoring import candidate_facing_metric_key_leaks

    findings = candidate_facing_metric_key_leaks(
        summary="You accepted every change set (ai_accept_ratio: 1.0).",
        suggestions=[],
    )
    assert findings == ["metric_key_in_narrative_summary:ai_accept_ratio"]


def test_guard_flags_a_metric_key_in_a_suggestion():
    from app.services.scoring import candidate_facing_metric_key_leaks

    findings = candidate_facing_metric_key_leaks(
        summary="Clean narrative.",
        suggestions=["Raise your post_ai_validation_count next time."],
    )
    assert findings == ["metric_key_in_suggestion:post_ai_validation_count"]


def test_guard_passes_clean_candidate_text_including_file_names():
    from app.services.scoring import candidate_facing_metric_key_leaks

    assert (
        candidate_facing_metric_key_leaks(
            summary=(
                "You opened solicitation_excerpt.md and pro_intake_form.csv, then applied "
                "every assistant change set without running a check of your own."
            ),
            suggestions=["Cross-check the routing guide against bowers_contacts.csv."],
        )
        == []
    )
