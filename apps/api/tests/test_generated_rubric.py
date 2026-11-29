"""Role-tailored rubric generation and scoring.

The model fills in five framework dimensions. The harness assigns their
weights. Rubric generation excludes Adaptive Flexibility. Generation fails
explicitly for malformed, incomplete, or leaky rubrics. The score result
reflects the generated dimension keys and assigned weights.
"""

from __future__ import annotations

import copy
import json

import pytest

from app.providers.contracts import ProviderOutput
from app.schemas.cases import CaseSpec
from app.services.generation import generate_from_case


# Pin the five framework keys independently of the generation code.
FRAMEWORK_RUBRIC_KEYS = ("delegation", "description", "discernment", "diligence", "deliver")

_BRIEFS = [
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


def _request_spec(prompt: str) -> dict:
    for line in prompt.splitlines():
        if line.startswith("REQUEST_SPEC_JSON:"):
            return json.loads(line.split(":", 1)[1])
    raise AssertionError("generation prompt is missing REQUEST_SPEC_JSON")


def _valid_rubric_payload() -> dict:
    """A well-formed, role-tailored rubric payload over the five fixed keys.

    The harness assigns weight and score_role to the model's dimensions.
    """
    return {
        "dimensions": [
            {
                "key": "delegation",
                "anchor": "Hands the assistant bounded reconciliation subtasks while keeping the final call.",
                "evaluation_points": [
                    "Asks the assistant to extract totals from named files, not to decide the answer",
                    "Keeps the discrepancy verdict and the memo owner-authored",
                ],
                "evidence_signals": ["materials_viewed", "assistant_message"],
                "common_failure_modes": ["accepts the assistant's first reconciliation without a check"],
                "score_bands": {
                    "1": "Pastes the task into AI and accepts the first total.",
                    "5": "AI is scoped to bounded extraction and used for checks, not as an oracle.",
                },
            },
            {
                "key": "description",
                "anchor": "Briefs the assistant with the schema, the source files, and the evidence standard.",
                "evaluation_points": [
                    "Names orders.csv and the dashboard summary as the only allowed sources",
                    "States which columns define a matched row before trusting any total",
                ],
                "evidence_signals": ["assistant_message", "sql_query_run"],
                "common_failure_modes": ["broad prompts with no source limits or field definitions"],
                "score_bands": {
                    "1": "Prompt invites summarization instead of a gradeable reconciliation.",
                    "5": "Prompt carries explicit fields, sources, and an evidence standard.",
                },
            },
            {
                "key": "discernment",
                "anchor": "Rejects plausible-but-unsupported totals and verifies them against the raw csv before shipping.",
                "evaluation_points": [
                    "Checks the assistant's totals against orders.csv rather than trusting the dashboard",
                    "Catches the row that the dashboard double-counts and names it",
                ],
                "evidence_signals": ["verification_step_completed", "sql_query_run"],
                "common_failure_modes": ["plausible-looking dashboard totals are accepted without verification"],
                "score_bands": {
                    "1": "Plausible-looking totals are accepted without verification.",
                    "5": "Conflicting or double-counted rows are explicitly flagged and reconciled.",
                },
            },
            {
                "key": "diligence",
                "anchor": "Keeps every reconciliation claim cited to a source figure and names remaining uncertainty.",
                "evaluation_points": [
                    "Records the query behind each headline number so it is auditable",
                    "Flags the rows it could not reconcile instead of hiding them",
                ],
                "evidence_signals": ["verification_step_completed", "session_submitted"],
                "common_failure_modes": ["final claims are polished but not traceable to a source figure"],
                "score_bands": {
                    "1": "Final claims are polished but not traceable to the source data.",
                    "5": "Every figure cites a query or file and names remaining uncertainty.",
                },
            },
            {
                "key": "deliver",
                "anchor": "Produces a concise memo a supervisor could review, reuse, and audit against the evidence.",
                "evaluation_points": [
                    "Leads with the reconciled figure and the size of the remaining gap",
                    "Separates verified findings from open items the operations lead must confirm",
                ],
                "evidence_signals": ["session_submitted"],
                "common_failure_modes": ["the memo is generic, overconfident, or omits the open items"],
                "score_bands": {
                    "1": "The memo is generic, overconfident, or not usable by the operations lead.",
                    "5": "The memo is short, audience-aware, caveated, and actionable.",
                },
            },
        ],
        "failure_modes": [
            "Ships a dashboard total without reconciling it against the csv.",
            "Presents an unverified figure as confirmed.",
        ],
    }


class _FakeCodesignProvider:
    """Emits both variant briefs and a (parameterizable) rubric payload."""

    def __init__(self, *, rubric_payload: object | None = None, rubric_content: str | None = None) -> None:
        self.variant_calls = 0
        self.rubric_calls = 0
        self._rubric_payload = _valid_rubric_payload() if rubric_payload is None else rubric_payload
        self._rubric_content = rubric_content  # raw override (for invalid-JSON cases)

    def _output(self, content: str) -> ProviderOutput:
        return ProviderOutput(
            content=content, model="gpt-5.3-codex", provider="litellm", latency_ms=10
        )

    def generate_variant(self, prompt: str, *, context=None) -> ProviderOutput:
        self.variant_calls += 1
        spec = _request_spec(prompt)
        variants = [
            {
                "prompt": _BRIEFS[idx % len(_BRIEFS)] + f" Session focus area {idx + 1}.",
                "skill": spec["skills"][idx % len(spec["skills"])],
                "difficulty_level": spec["difficulty_levels"][idx % len(spec["difficulty_levels"])],
                "estimated_minutes": 10 + (idx * 3) % 30,
            }
            for idx in range(spec["variant_count"])
        ]
        return self._output(json.dumps({"variants": variants}))

    def generate_rubric(self, prompt: str, *, context=None) -> ProviderOutput:
        self.rubric_calls += 1
        content = self._rubric_content if self._rubric_content is not None else json.dumps(self._rubric_payload)
        return self._output(content)


def _patch_provider(monkeypatch, provider: _FakeCodesignProvider) -> None:
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)


# --------------------------------------------------------------------------- #
# 1. Full-dimension emission replaces the 2-dim default
# --------------------------------------------------------------------------- #

def test_generated_rubric_emits_full_dimensions_via_generate_rubric_call(monkeypatch):
    provider = _FakeCodesignProvider()
    _patch_provider(monkeypatch, provider)

    result = generate_from_case(_demo_case(), variant_count=12)

    # The codesign rubric seam is actually exercised (dead today).
    assert provider.rubric_calls == 1, "generate_from_case must call provider.generate_rubric"

    rubric = result.rubric
    keys = [d.key for d in rubric.dimensions]
    # The 2-dim literal default and the block-catalog dims are both gone.
    assert set(keys) == set(FRAMEWORK_RUBRIC_KEYS)
    assert "problem_framing" not in keys and "evidence_reasoning" not in keys
    assert "sql_quality" not in keys and "decision_quality" not in keys

    # Each dimension carries full model-authored depth.
    for dim in rubric.dimensions:
        assert dim.anchor.strip()
        assert dim.evaluation_points, f"{dim.key} missing evaluation_points"
        assert dim.evidence_signals, f"{dim.key} missing evidence_signals"
        assert dim.common_failure_modes, f"{dim.key} missing common_failure_modes"
        assert dim.score_bands, f"{dim.key} missing score_bands"
        # Band anchors are integer strings in 1..5, with the 1 and 5 anchors present.
        assert {"1", "5"} <= set(dim.score_bands)
        for band in dim.score_bands:
            assert band.isdigit() and 1 <= int(band) <= 5


# --------------------------------------------------------------------------- #
# 2. Framework-fixed keys/weights enforced
# --------------------------------------------------------------------------- #

def test_generated_rubric_weights_are_harness_fixed(monkeypatch):
    # Model under-weights discernment and over-weights delegation; the harness
    # must overwrite with the equal framework weights.
    payload = _valid_rubric_payload()
    for dim in payload["dimensions"]:
        dim["weight"] = 9.0  # adversarial: model-supplied weights must be ignored
    provider = _FakeCodesignProvider(rubric_payload=payload)
    _patch_provider(monkeypatch, provider)

    result = generate_from_case(_demo_case(), variant_count=12)

    weight_by_key = {d.key: d.weight for d in result.rubric.dimensions}
    assert weight_by_key["discernment"] == 1.0
    for key in ("delegation", "description", "diligence", "deliver"):
        assert weight_by_key[key] == 1.0
    assert all(d.score_role == "primary" for d in result.rubric.dimensions)


def test_generated_rubric_missing_required_key_fails_job(monkeypatch):
    payload = _valid_rubric_payload()
    payload["dimensions"] = [d for d in payload["dimensions"] if d["key"] != "discernment"]
    provider = _FakeCodesignProvider(rubric_payload=payload)
    _patch_provider(monkeypatch, provider)

    with pytest.raises((RuntimeError, ValueError)):
        generate_from_case(_demo_case(), variant_count=12)


def test_generated_rubric_unexpected_key_fails_job(monkeypatch):
    payload = _valid_rubric_payload()
    extra = copy.deepcopy(payload["dimensions"][0])
    extra["key"] = "vibes"  # not a framework key
    payload["dimensions"].append(extra)
    provider = _FakeCodesignProvider(rubric_payload=payload)
    _patch_provider(monkeypatch, provider)

    with pytest.raises((RuntimeError, ValueError)):
        generate_from_case(_demo_case(), variant_count=12)


# --------------------------------------------------------------------------- #
# 3. Malformed/incomplete rubric fails the job explicitly — no fallback
# --------------------------------------------------------------------------- #

def test_malformed_rubric_json_fails_without_2dim_fallback(monkeypatch):
    provider = _FakeCodesignProvider(rubric_content="not json at all")
    _patch_provider(monkeypatch, provider)

    with pytest.raises((RuntimeError, ValueError)):
        generate_from_case(_demo_case(), variant_count=12)


def test_incomplete_dimension_depth_fails_job(monkeypatch):
    # A dimension with empty evaluation_points is a synthesis failure.
    payload = _valid_rubric_payload()
    payload["dimensions"][2]["evaluation_points"] = []
    provider = _FakeCodesignProvider(rubric_payload=payload)
    _patch_provider(monkeypatch, provider)

    with pytest.raises((RuntimeError, ValueError)):
        generate_from_case(_demo_case(), variant_count=12)


def test_noninteger_score_band_fails_job(monkeypatch):
    payload = _valid_rubric_payload()
    payload["dimensions"][0]["score_bands"] = {"weak": "…", "strong": "…"}
    provider = _FakeCodesignProvider(rubric_payload=payload)
    _patch_provider(monkeypatch, provider)

    with pytest.raises((RuntimeError, ValueError)):
        generate_from_case(_demo_case(), variant_count=12)


# --------------------------------------------------------------------------- #
# 4. Leakage guards extended to the new rubric fields
# --------------------------------------------------------------------------- #

def test_rubric_leakage_in_evaluation_points_is_caught(monkeypatch):
    payload = _valid_rubric_payload()
    payload["dimensions"][2]["evaluation_points"].append(
        "The correct answer is that revenue is overstated by exactly 12.4 percent."
    )
    provider = _FakeCodesignProvider(rubric_payload=payload)
    _patch_provider(monkeypatch, provider)

    with pytest.raises((RuntimeError, ValueError)):
        generate_from_case(_demo_case(), variant_count=12)


def test_rubric_leakage_in_score_bands_is_caught(monkeypatch):
    payload = _valid_rubric_payload()
    payload["dimensions"][2]["score_bands"]["5"] = "Matches the gold output exactly."
    provider = _FakeCodesignProvider(rubric_payload=payload)
    _patch_provider(monkeypatch, provider)

    with pytest.raises((RuntimeError, ValueError)):
        generate_from_case(_demo_case(), variant_count=12)


# --------------------------------------------------------------------------- #
# 5. Scorer consumes the generated dimensions (keys AND weights surface)
# --------------------------------------------------------------------------- #
