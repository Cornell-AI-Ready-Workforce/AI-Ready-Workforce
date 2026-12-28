
import pytest

from app.schemas.cases import CaseSpec
from app.services.generation import (
    VARIANT_DIFFICULTY_LEVELS,
    AuthoredContentValidationError,
    _validate_rubric_dimensions,
    generate_from_authored_case,
)
from app.services.job_errors import stored_job_error_detail
from app.services.jobs import ERROR_CODE_VALIDATION, _failed_step_for
from app.services.scenario_manifest import REQUIRED_MANIFEST_KEYS, validate_manifest_mapping

_FRAMEWORK_KEYS = ("delegation", "description", "discernment", "diligence", "deliver")


def _valid_rubric_payload() -> dict:
    return {
        "dimensions": [
            {
                "key": key,
                "anchor": f"Role-tailored {key} behavior for the reconciliation task.",
                "evaluation_points": [f"Observed {key} behavior is grounded in the provided materials."],
                "evidence_signals": ["verification_step_completed"],
                "common_failure_modes": [f"The candidate does not demonstrate {key} in the work trace."],
                "score_bands": {
                    "1": f"Little observable {key} evidence.",
                    "5": f"Strong observable {key} evidence.",
                },
            }
            for key in _FRAMEWORK_KEYS
        ],
        "failure_modes": ["Claims are not traceable to the supplied materials."],
    }


def _authored_inputs() -> tuple[CaseSpec, dict]:
    case = CaseSpec(
        tenant_id="tenant_a",
        title="Artifact grounding audit",
        scenario="Prepare an executive response from the supplied source.",
        artifacts=[
            {
                "type": "pdf",
                "name": "quarterly_report.pdf",
                "description": "Draft",
            }
        ],
        metrics=[],
        allowed_tools=["copilot"],
        simulator_block_ids=["stakeholder_communication"],
        simulator_tool_ids=["copilot"],
    )
    prompts = [
        "Draft an executive update that distinguishes known facts from open questions. Finish with the next decision and owner.",
        "Draft a concise leadership memo that orders unresolved issues by urgency. Include one immediate follow-up action.",
        "Draft a stakeholder note that separates observed conditions from assumptions. Close with the responsible team.",
        "Draft a decision brief that compares the available options and their risks. Recommend the safest next step.",
        "Draft an operational handoff that records dependencies and deadlines. Make remaining uncertainty explicit.",
    ]
    authored_content = {
        "attempts": {
            "attempt_1": {
                "variants": [
                    {
                        "prompt": prompt,
                        "skill": "communication",
                        "difficulty_level": difficulty,
                        "estimated_minutes": 20 + (index * 5),
                    }
                    for index, (prompt, difficulty) in enumerate(
                        zip(prompts, VARIANT_DIFFICULTY_LEVELS, strict=True)
                    )
                ]
            }
        },
        "rubric": _valid_rubric_payload(),
    }
    return case, authored_content


def test_authored_grounding_ignores_generic_artifact_description_words():
    case, authored_content = _authored_inputs()

    result = generate_from_authored_case(
        case,
        authored_content=authored_content,
        attempt_keys=["attempt_1"],
        variant_count=5,
    )

    assert (
        result.task_family.generation_diagnostics[
            "grounding_coverage_score"
        ]
        == 0.0
    )


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("anchor", 7, "rubric_dimension_incomplete:delegation:anchor"),
        (
            "evaluation_points",
            [{"answer": 1}],
            "rubric_dimension_incomplete:delegation:evaluation_points",
        ),
        ("score_bands", {"1": 1, "5": 5}, "rubric_score_band_invalid:delegation:1"),
        (
            "evidence_signals",
            ["not_registered_event"],
            "rubric_dimension_incomplete:delegation:evidence_signals",
        ),
    ],
)
def test_generated_rubric_rejects_wrong_typed_or_unregistered_depth(field, value, error):
    payload = _valid_rubric_payload()
    payload["dimensions"][0][field] = value

    with pytest.raises(RuntimeError, match=error):
        _validate_rubric_dimensions(payload)


def test_generated_rubric_rejects_non_ascii_score_band_with_contract_error():
    payload = _valid_rubric_payload()
    band = chr(0x00B2)
    payload["dimensions"][0]["score_bands"][band] = "Not an ASCII score band."

    with pytest.raises(RuntimeError, match=f"rubric_score_band_invalid:delegation:{band}"):
        _validate_rubric_dimensions(payload)


def test_authored_rubric_weights_are_fixed_by_the_framework():
    payload = _valid_rubric_payload()
    for dimension in payload["dimensions"]:
        dimension["weight"] = 9.0

    assert {dimension.weight for dimension in _validate_rubric_dimensions(payload)} == {1.0}


def _set_variant(content: dict, field: str, value: object) -> None:
    content["attempts"]["attempt_1"]["variants"][0][field] = value


@pytest.mark.parametrize(
    ("mutate", "error"),
    [
        (lambda content: _set_variant(content, "difficulty_level", "warmup"), "variant_difficulty_invalid"),
        (lambda content: _set_variant(content, "estimated_minutes", 240), "variant_minutes_out_of_range"),
        (lambda content: content["rubric"]["dimensions"][2]["evaluation_points"].append(
            "The correct answer is 12.4 percent."), "rubric_leakage_detected"),
        (lambda content: content["rubric"]["dimensions"][2]["score_bands"].update(
            {"5": "Matches the gold output exactly."}), "rubric_leakage_detected"),
    ],
)
def test_authored_generation_rejects_invalid_variants_and_rubric_leakage(mutate, error):
    case, authored_content = _authored_inputs()
    mutate(authored_content)

    with pytest.raises(AuthoredContentValidationError, match=error):
        generate_from_authored_case(
            case, authored_content=authored_content, attempt_keys=["attempt_1"], variant_count=5,
        )


@pytest.mark.parametrize(
    ("control", "value"),
    [("model_override", "gemini/gemini-4-neon"), ("reasoning_effort", "high"), ("thinking_budget_tokens", 1024)],
)
def test_manifest_rejects_model_controls(control, value):
    manifest = dict.fromkeys(REQUIRED_MANIFEST_KEYS) | {
        "variant_intent": {"variant_count": 5}, "generation_mode": "authored", control: value,
    }

    with pytest.raises(ValueError, match=f"manifest {control} is not allowed"):
        validate_manifest_mapping(manifest)


def test_stored_failures_of_the_retired_generation_model_mode_keep_step_and_code() -> None:
    for detail, step in (
        ("material_synthesis_source_pack_missing", "persist_outputs"),
        ("material_synthesis_persist_missing:ai_use_policy", "persist_outputs"),
        ("material_synthesis_ungrounded:known_failure_cases", "generate_content"),
    ):
        assert _failed_step_for("generate", ERROR_CODE_VALIDATION, detail) == step
        assert detail.partition(":")[0] in stored_job_error_detail(detail)
