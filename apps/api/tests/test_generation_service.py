import json

import pytest

from app.schemas.cases import CaseSpec
from app.services.generation import (
    VARIANT_DIFFICULTY_LEVELS,
    _material_synthesis_specs,
    _validate_rubric_dimensions,
    _validate_synthesized_materials,
    generate_from_authored_case,
    generate_from_case,
)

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


def _request_spec(prompt: str) -> dict:
    for line in prompt.splitlines():
        if line.startswith("REQUEST_SPEC_JSON:"):
            return json.loads(line.split(":", 1)[1])
    raise AssertionError("generation prompt is missing REQUEST_SPEC_JSON")


class _FakeProvider:
    def __init__(self, *, rubric_payload: dict | None = None) -> None:
        self.variant_calls = 0
        self.rubric_calls = 0
        self.call_contexts = []
        self.variant_prompts = []
        self.rubric_prompts = []
        self.rubric_payload = rubric_payload or _valid_rubric_payload()

    def generate_variant(self, prompt: str, *, context=None):
        self.variant_calls += 1
        self.call_contexts.append(context)
        self.variant_prompts.append(prompt)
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
        payload = {"variants": variants}
        synthesis_spec = spec.get("material_synthesis")
        if isinstance(synthesis_spec, dict):
            role_context = synthesis_spec["role_context"]
            business_unit = role_context["business_unit"]
            payload.update(
                {
                    "materials": [
                        {
                            "id": item["id"],
                            "content": (
                                f"Synthetic {item['title']} for {business_unit}, grounded in "
                                f"{item['grounding_hint']}"
                            ),
                        }
                        for item in synthesis_spec["materials"]
                    ],
                    "hidden_ground_truth": (
                        f"For {business_unit}, reviewers should verify the queue evidence before escalation."
                    ),
                    "known_failure_cases": [
                        "Escalates a queue item without checking the supplied policy constraints."
                    ],
                }
            )
        return type(
            "Output",
            (),
            {
                "content": json.dumps(payload),
                "model": "gpt-5.3-codex",
                "provider": "litellm",
                "latency_ms": 12,
            },
        )()

    def generate_rubric(self, prompt: str, *, context=None):
        self.rubric_calls += 1
        self.call_contexts.append(context)
        self.rubric_prompts.append(prompt)
        return type(
            "Output",
            (),
            {
                "content": json.dumps(self.rubric_payload),
                "model": "gpt-5.3-codex",
                "provider": "litellm",
                "latency_ms": 10,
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


def _material_title_case(*titles: str) -> CaseSpec:
    return _demo_case().model_copy(
        update={"artifacts": [{"type": "md", "name": title} for title in titles]}
    )


def _material_synthesis_context() -> dict:
    return {
        "role_focus": "operations analyst",
        "role_context": {"business_unit": "Operations"},
        "job_description": "Reconcile operational evidence.",
        "core_task_description": "Review queue evidence.",
        "materials_hints": [
            {"name": "orders.csv", "hint": "First intake material"},
        ],
    }


def test_authored_grounding_ignores_generic_artifact_description_words():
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


def _two_material_synthesis_context() -> dict:
    return {
        **_material_synthesis_context(),
        "materials_hints": [
            {"name": "intake_material_1.md", "hint": "First intake material"},
            {"name": "intake_material_2.md", "hint": "Second intake material"},
        ],
    }


def test_live_generation_uses_structured_variant_then_rubric_calls(monkeypatch):
    provider = _FakeProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    result = generate_from_case(_demo_case(), variant_count=12)

    assert provider.variant_calls == 1
    assert provider.rubric_calls == 1
    assert [context.purpose for context in provider.call_contexts] == [
        "generate_variant_briefs",
        "generate_rubric_dimensions",
    ]
    variants = result.task_family.variants
    assert len(variants) == 12
    # The model's brief IS the candidate text, verbatim — no template wrapper.
    assert variants[0].prompt.startswith("Reconcile the totals in orders.csv")
    assert variants[0].skill in {"sql", "python", "dashboard"}
    assert variants[0].difficulty_level
    assert variants[0].estimated_minutes is not None


def test_role_material_synthesis_uses_worker_call_context_and_returns_real_grounding(monkeypatch):
    provider = _FakeProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)
    case = _demo_case()

    result = generate_from_case(
        case,
        variant_count=12,
        job_id="job_worker_synthesis",
        material_synthesis_context={
            "role_focus": "customer_operations_manager",
            "role_context": {
                "business_unit": "Customer Operations",
                "role_level": "frontline manager",
            },
            "job_description": "Review risky queues and prepare evidence-backed escalations.",
            "core_task_description": "Reconcile a queue snapshot against policy before escalating.",
            "materials_hints": [
                {
                    "name": "orders.csv",
                    "hint": "orders.csv with queue evidence",
                }
            ],
        },
    )

    assert [context.purpose for context in provider.call_contexts] == [
        "generate_variant_briefs",
        "generate_rubric_dimensions",
    ]
    assert {context.job_id for context in provider.call_contexts} == {"job_worker_synthesis"}
    assert {context.case_id for context in provider.call_contexts} == {str(case.id)}
    assert result.synthesized_materials
    assert all(material.metadata.get("is_placeholder") is not True for material in result.synthesized_materials)
    assert any(material.id == "hidden_ground_truth" for material in result.synthesized_materials)
    assert any(material.id == "known_failure_cases" for material in result.synthesized_materials)
    assert "Customer Operations" in " ".join(material.content for material in result.synthesized_materials)


def test_material_hint_mappings_remain_structured_in_variant_and_rubric_requests(
    monkeypatch,
):
    provider = _FakeProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)
    context = {
        "role_focus": "customer_operations_manager",
        "role_context": {"business_unit": "Customer Operations"},
        "job_description": "Review risky queues and prepare evidence-backed escalations.",
        "core_task_description": "Reconcile a queue snapshot against policy.",
        "materials_hints": [
            {
                "name": "orders.csv",
                "hint": "orders.csv with queue evidence",
            }
        ],
    }

    generate_from_case(
        _demo_case(),
        variant_count=12,
        material_synthesis_context=context,
    )

    request_spec = _request_spec(provider.variant_prompts[-1])
    assert request_spec["material_synthesis"]["materials_hints"] == context["materials_hints"]
    role_context_line = next(
        line
        for line in provider.rubric_prompts[-1].splitlines()
        if line.startswith("Role context JSON:")
    )
    rubric_role_context = json.loads(role_context_line.split(":", 1)[1])
    assert rubric_role_context["materials_hints"] == context["materials_hints"]


@pytest.mark.parametrize(
    "material_name",
    [
        "queue snapshot.csv",
        "queue snapshot.csv",
        "queue\tsnapshot.csv",
    ],
)
def test_material_synthesis_rejects_artifact_names_with_whitespace_before_generation(
    monkeypatch,
    material_name: str,
):
    provider = _FakeProvider()
    monkeypatch.setattr(
        "app.services.generation.get_codesign_provider",
        lambda **_: provider,
    )
    context = {
        **_material_synthesis_context(),
        "materials_hints": [
            {
                "name": material_name,
                "hint": "Order export with reconciliation evidence",
            }
        ],
    }

    with pytest.raises(
        ValueError,
        match="material_synthesis_artifact_name_invalid:1",
    ):
        generate_from_case(
            _material_title_case(material_name),
            variant_count=12,
            material_synthesis_context=context,
        )

    assert provider.variant_calls == 0
    assert provider.rubric_calls == 0


def test_material_grounding_instruction_only_appears_with_synthesis_context(monkeypatch):
    provider = _FakeProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)
    instruction = (
        "Every known_failure_cases entry and hidden_ground_truth must reference at least one "
        "synthesized material by its title or id."
    )

    separation_instruction = (
        "Write hidden_ground_truth and known_failure_cases as reviewer-only text in their own words. "
        "Do not reuse any complete 4-5-word sentence fragment or any run of 6 or more consecutive "
        "words from candidate materials or variant prompts, except wording drawn from the supplied "
        "case title/scenario, role focus/context, job and core-task descriptions, material hints, "
        "source-grounding hint, approved artifact references, or material specification fields "
        "(including the material titles and ids required above); reuse such supplied wording "
        "verbatim, and when naming several materials, give their titles/ids as a comma-separated "
        "list."
    )

    generate_from_case(_demo_case(), variant_count=12)
    prompt = provider.variant_prompts[-1]
    assert "analysis_summary" not in prompt
    assert "\nDeliverables:" not in prompt
    assert "deliverables" not in _request_spec(prompt)
    assert (
        "When a brief names a deliverable, reference it only in the "
        "<deliverable_id>.<ext> filename form, for example example_output.csv, "
        "and never as a bare internal deliverable id."
    ) in prompt
    assert instruction not in prompt
    assert separation_instruction not in prompt

    generate_from_case(
        _demo_case(),
        variant_count=12,
        material_synthesis_context={
            "role_focus": "customer_operations_manager",
            "role_context": {"business_unit": "Customer Operations"},
            "job_description": "Review risky queues and prepare evidence-backed escalations.",
            "core_task_description": "Reconcile a queue snapshot against policy.",
            "materials_hints": [
                {
                    "name": "orders.csv",
                    "hint": "orders.csv with queue evidence",
                }
            ],
        },
    )
    assert instruction in provider.variant_prompts[-1]
    assert separation_instruction in provider.variant_prompts[-1]




def test_candidate_variant_rejects_underscore_grounding_key_echoes(monkeypatch):
    class _UnderscoreLeakProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["variants"][0]["prompt"] += (
                " Review hidden_ground_truth and known_failure_cases before replying."
            )
            output.content = json.dumps(payload)
            return output

    provider = _UnderscoreLeakProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(
        ValueError,
        match="candidate_prompt_leakage_detected:hidden_ground_truth,known_failure_cases",
    ):
        generate_from_case(_demo_case(), variant_count=12)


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


@pytest.mark.parametrize(
    ("payload_update", "error"),
    [
        (
            {"materials": [{"id": "brief", "content": 7}]},
            "material_synthesis_incomplete:brief:content",
        ),
        ({"hidden_ground_truth": 9}, "material_synthesis_incomplete:hidden_ground_truth"),
        ({"known_failure_cases": [False]}, "material_synthesis_incomplete:known_failure_cases"),
    ],
)
def test_material_synthesis_rejects_non_string_content(payload_update, error):
    payload = {
        "materials": [
            {
                "id": "brief",
                "content": "Grounding for the queue evidence gives candidates several records to inspect.",
            }
        ],
        "hidden_ground_truth": (
            "Reviewers verify the queue grounding against policy before accepting an escalation."
        ),
        "known_failure_cases": [
            "The candidate escalates the queue without checking the supplied grounding evidence."
        ],
        **payload_update,
    }

    with pytest.raises(ValueError, match=error):
        _validate_synthesized_materials(
            payload,
            material_specs=[
                {
                    "id": "brief",
                    "title": "Brief",
                    "artifact_name": "brief.md",
                    "artifact_type": "md",
                    "grounding_hint": "Grounding",
                }
            ],
        )


@pytest.mark.parametrize(
    ("content", "error"),
    [
        ("N/A", "material_synthesis_incomplete:brief:content"),
        (
            "This astronomy note discusses telescopes, galaxies, planets, stellar orbits, and nothing else.",
            "material_synthesis_ungrounded:brief",
        ),
    ],
)
def test_material_synthesis_rejects_vacuous_or_ungrounded_candidate_content(content, error):
    payload = {
        "materials": [{"id": "brief", "content": content}],
        "hidden_ground_truth": (
            "Reviewers verify the queue evidence against policy before accepting an escalation."
        ),
        "known_failure_cases": [
            "The candidate escalates the queue without checking the supplied policy evidence."
        ],
    }

    with pytest.raises(ValueError, match=error):
        _validate_synthesized_materials(
            payload,
            material_specs=[
                {
                    "id": "brief",
                    "title": "Queue brief",
                    "artifact_name": "queue_brief.md",
                    "artifact_type": "md",
                    "grounding_hint": "queue evidence and escalation policy",
                }
            ],
        )


def test_material_synthesis_reserves_harness_owned_material_ids():
    case = _demo_case().model_copy(
        update={"artifacts": [{"type": "md", "name": "hidden_ground_truth.md"}]}
    )

    specs = _material_synthesis_specs(
        case,
        {
            "role_focus": "operations reviewer",
            "role_context": {"business_unit": "Operations"},
            "job_description": "Review queue evidence.",
            "core_task_description": "Check escalation policy.",
            "materials_hints": [
                {
                    "name": "hidden_ground_truth.md",
                    "hint": "hidden_ground_truth",
                }
            ],
        },
    )

    candidate_ids = {spec["id"] for spec in specs}
    assert len(candidate_ids) == len(specs)
    assert candidate_ids.isdisjoint(
        {"ai_use_policy", "hidden_ground_truth", "known_failure_cases"}
    )


@pytest.mark.parametrize(
    ("hint", "artifact_name"),
    [
        ("queue.csv with synthetic escalation records", "queue.csv"),
    ],
)
def test_material_synthesis_specs_use_case_artifact_name_instead_of_hint_text(
    hint,
    artifact_name,
):
    case = _demo_case().model_copy(
        update={"artifacts": [{"type": "md", "name": artifact_name}]}
    )

    specs = _material_synthesis_specs(
        case,
        {
            **_material_synthesis_context(),
            "materials_hints": [
                {
                    "name": "hint_name_is_not_authoritative.md",
                    "hint": hint,
                }
            ],
        },
    )

    assert specs[1]["artifact_name"] == artifact_name
    assert specs[1]["title"] == artifact_name
    assert specs[1]["grounding_hint"] == hint




@pytest.mark.parametrize(
    "artifact_name",
    [
        "Prior awards and eligibility constraints summary",
        "",
        None,
    ],
)
def test_material_synthesis_specs_reject_non_identifier_artifact_name(
    artifact_name,
):
    case = _demo_case().model_copy(
        update={
            "artifacts": [
                {
                    "type": "md",
                    "name": artifact_name,
                    "description": "Eligibility records and policy evidence",
                }
            ]
        }
    )

    with pytest.raises(
        ValueError,
        match="material_synthesis_artifact_name_invalid:1",
    ):
        _material_synthesis_specs(
            case,
            {
                **_material_synthesis_context(),
                "materials_hints": [
                    {
                        "name": "eligibility_records.md",
                        "hint": "Eligibility records and policy evidence",
                    }
                ],
            },
        )


def test_reviewer_grounding_rejects_recombined_prose_artifact_name_vocabulary(
    monkeypatch,
):
    leaked_phrase = "Eligibility summary and prior awards constraints."

    class _ProseArtifactNameProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][1]["content"] += f" {leaked_phrase}"
            payload["known_failure_cases"] = [
                f"Inspect eligibility records before review today. {leaked_phrase}"
            ]
            output.content = json.dumps(payload)
            return output

    provider = _ProseArtifactNameProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)
    case = _demo_case().model_copy(
        update={
            "artifacts": [
                {
                    "type": "md",
                    "name": "prior_awards_and_eligibility_constraints.md",
                    "description": "Eligibility records and policy evidence",
                }
            ]
        }
    )

    with pytest.raises(ValueError) as exc_info:
        generate_from_case(
            case,
            variant_count=12,
            material_synthesis_context={
                **_material_synthesis_context(),
                "materials_hints": [
                    {
                        "name": "prior_awards_and_eligibility_constraints.md",
                        "hint": "Eligibility records and policy evidence",
                    }
                ],
            },
        )

    assert str(exc_info.value) == (
        "candidate_prompt_leakage_detected:reviewer_grounding_overlap:"
        'known_failure_cases:"eligibility summary and prior awards constraints"'
    )


def test_verbatim_rubric_text_cannot_cross_into_candidate_materials(monkeypatch):
    secret = "Queue seventeen must be escalated before noon today."

    class _CrossChannelProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][0]["content"] += f" {secret}"
            output.content = json.dumps(payload)
            return output

        def generate_rubric(self, prompt: str, *, context=None):
            payload = _valid_rubric_payload()
            payload["dimensions"][0]["evaluation_points"].append(secret)
            self.rubric_payload = payload
            return super().generate_rubric(prompt, context=context)

    provider = _CrossChannelProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(RuntimeError) as exc_info:
        generate_from_case(
            _demo_case(),
            variant_count=12,
            memory_context=f"Reviewer memory: {secret}",
            material_synthesis_context={
                "role_focus": "operations analyst",
                "role_context": {"business_unit": "Operations"},
                "job_description": "Reconcile operational evidence.",
                "core_task_description": "Review queue evidence.",
                "materials_hints": [
                    {"name": "orders.csv", "hint": "orders.csv"},
                ],
            },
        )
    assert str(exc_info.value) == (
        'rubric_leakage_detected:cross_channel_verbatim_overlap:'
        '"queue seventeen must be escalated before"'
    )


def test_reviewer_grounding_cannot_cross_into_candidate_materials(monkeypatch):
    secret = "Queue seventeen is fraudulent."

    class _ReviewerLeakProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][0]["content"] += f" {secret}"
            payload["hidden_ground_truth"] += f" {secret}"
            output.content = json.dumps(payload)
            return output

    provider = _ReviewerLeakProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(ValueError) as exc_info:
        generate_from_case(
            _demo_case(),
            variant_count=12,
            material_synthesis_context={
                "role_focus": "operations analyst",
                "role_context": {"business_unit": "Operations"},
                "job_description": "Reconcile operational evidence.",
                "core_task_description": "Review queue evidence.",
                "materials_hints": [
                    {"name": "orders.csv", "hint": "orders.csv"},
                ],
            },
        )
    assert str(exc_info.value) == (
        'candidate_prompt_leakage_detected:reviewer_grounding_overlap:'
        'hidden_ground_truth:"queue seventeen is fraudulent"'
    )


def test_reviewer_grounding_cannot_cross_into_candidate_variants(monkeypatch):
    secret = "Escalate queue seventeen before noon."

    class _ReviewerLeakProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["variants"][0]["prompt"] += f" {secret}"
            payload["known_failure_cases"][0] += f" {secret}"
            output.content = json.dumps(payload)
            return output

    provider = _ReviewerLeakProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(ValueError) as exc_info:
        generate_from_case(
            _demo_case(),
            variant_count=12,
            material_synthesis_context={
                "role_focus": "operations analyst",
                "role_context": {"business_unit": "Operations"},
                "job_description": "Reconcile operational evidence.",
                "core_task_description": "Review queue evidence.",
                "materials_hints": [
                    {"name": "orders.csv", "hint": "orders.csv"},
                ],
            },
        )
    assert str(exc_info.value) == (
        'candidate_prompt_leakage_detected:reviewer_grounding_overlap:'
        'known_failure_cases:"escalate queue seventeen before noon"'
    )


def test_reviewer_grounding_rejects_recombined_case_prose_vocabulary(monkeypatch):
    leaked_phrase = "Resolve the duplicate directory record before the shortlist lead."

    class _RecombinedProseLeakProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][0]["content"] += f" {leaked_phrase}"
            payload["hidden_ground_truth"] = (
                "Faculty reviewers inspect directory records before accepting the completed shortlist."
            )
            payload["known_failure_cases"] = [leaked_phrase]
            output.content = json.dumps(payload)
            return output

    provider = _RecombinedProseLeakProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(ValueError) as exc_info:
        generate_from_case(
            _material_title_case("directory_cleanup.md", "shortlist_review.md"),
            variant_count=12,
            material_synthesis_context={
                "role_focus": "faculty operations",
                "role_context": {"business_unit": "Academic Affairs"},
                "job_description": "Resolve each duplicate record before review.",
                "core_task_description": "Lead the faculty review.",
                "materials_hints": [
                    {"name": "directory_cleanup.md", "hint": "directory cleanup"},
                    {"name": "shortlist_review.md", "hint": "shortlist review"},
                ],
            },
        )

    assert str(exc_info.value) == (
        'candidate_prompt_leakage_detected:reviewer_grounding_overlap:'
        'known_failure_cases:"resolve the duplicate directory record before"'
    )


def test_cross_channel_rubric_rejects_recombined_case_prose_vocabulary(monkeypatch):
    leaked_phrase = "Resolve the duplicate directory record before the shortlist lead."
    rubric_payload = _valid_rubric_payload()
    rubric_payload["dimensions"][0]["evaluation_points"].append(leaked_phrase)

    class _RecombinedProseLeakProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][0]["content"] += f" {leaked_phrase}"
            payload["hidden_ground_truth"] = (
                "Faculty reviewers inspect directory records before accepting the completed shortlist."
            )
            payload["known_failure_cases"] = [
                "Faculty reviewers omit the directory record and shortlist evidence."
            ]
            output.content = json.dumps(payload)
            return output

    provider = _RecombinedProseLeakProvider(rubric_payload=rubric_payload)
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(RuntimeError) as exc_info:
        generate_from_case(
            _material_title_case("directory_cleanup.md", "shortlist_review.md"),
            variant_count=12,
            material_synthesis_context={
                "role_focus": "faculty operations",
                "role_context": {"business_unit": "Academic Affairs"},
                "job_description": "Resolve each duplicate record before review.",
                "core_task_description": "Lead the faculty review.",
                "materials_hints": [
                    {"name": "directory_cleanup.md", "hint": "directory cleanup"},
                    {"name": "shortlist_review.md", "hint": "shortlist review"},
                ],
            },
        )

    assert str(exc_info.value) == (
        'rubric_leakage_detected:cross_channel_verbatim_overlap:'
        '"resolve the duplicate directory record before"'
    )


def test_reviewer_grounding_rejects_copula_between_allowed_identifiers(monkeypatch):
    leaked_phrase = "The duplicate record is the lead. Review it today."

    class _CopulaLeakProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][0]["content"] += f" {leaked_phrase}"
            payload["known_failure_cases"] = [leaked_phrase]
            output.content = json.dumps(payload)
            return output

    provider = _CopulaLeakProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)
    case = _demo_case().model_copy(
        update={
            "title": "Duplicate Record",
            "artifacts": [{"type": "md", "name": "lead.md"}],
        }
    )

    with pytest.raises(ValueError) as exc_info:
        generate_from_case(
            case,
            variant_count=12,
            material_synthesis_context=_material_synthesis_context(),
        )

    assert str(exc_info.value) == (
        'candidate_prompt_leakage_detected:reviewer_grounding_overlap:'
        'known_failure_cases:"the duplicate record is the lead"'
    )


def test_reviewer_grounding_title_list_still_rejects_unshared_content(monkeypatch):
    leaked_phrase = "duplicate totals in intake_material_1.md and"

    class _MaterialTitleLeakProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][0]["content"] += f" Verify {leaked_phrase} explain the discrepancy."
            payload["known_failure_cases"] = [
                f"Reject {leaked_phrase} document the issue."
            ]
            output.content = json.dumps(payload)
            return output

    provider = _MaterialTitleLeakProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(ValueError) as exc_info:
        generate_from_case(
            _material_title_case("intake_material_1.md", "intake_material_2.md"),
            variant_count=12,
            material_synthesis_context=_two_material_synthesis_context(),
        )

    assert str(exc_info.value) == (
        'candidate_prompt_leakage_detected:reviewer_grounding_overlap:'
        'known_failure_cases:"duplicate totals in intake material 1"'
    )


def test_reviewer_grounding_title_list_still_rejects_quantifier(monkeypatch):
    leaked_phrase = "all intake_material_1.md and"

    class _MaterialTitleLeakProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][0]["content"] += (
                f" {leaked_phrase} candidate evidence remains visible."
            )
            payload["known_failure_cases"] = [
                f"{leaked_phrase} omitted checks leave the review incomplete."
            ]
            output.content = json.dumps(payload)
            return output

    provider = _MaterialTitleLeakProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(ValueError) as exc_info:
        generate_from_case(
            _material_title_case("intake_material_1.md", "intake_material_2.md"),
            variant_count=12,
            material_synthesis_context=_two_material_synthesis_context(),
        )

    assert str(exc_info.value) == (
        'candidate_prompt_leakage_detected:reviewer_grounding_overlap:'
        'known_failure_cases:"all intake material 1 md and"'
    )



def test_reviewer_grounding_title_list_still_rejects_negation(monkeypatch):
    leaked_phrase = "not intake_material_1.md and"

    class _MaterialTitleLeakProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][0]["content"] += (
                f" {leaked_phrase} candidate evidence remains visible."
            )
            payload["known_failure_cases"] = [
                f"{leaked_phrase} omitted checks leave the review incomplete."
            ]
            output.content = json.dumps(payload)
            return output

    provider = _MaterialTitleLeakProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(ValueError) as exc_info:
        generate_from_case(
            _material_title_case("intake_material_1.md", "intake_material_2.md"),
            variant_count=12,
            material_synthesis_context=_two_material_synthesis_context(),
        )

    assert str(exc_info.value) == (
        'candidate_prompt_leakage_detected:reviewer_grounding_overlap:'
        'known_failure_cases:"not intake material 1 md and"'
    )


def test_candidate_materials_reject_rubric_scaffolding(monkeypatch):
    class _MaterialScaffoldingProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            payload["materials"][0]["content"] += " Use the rubric and scoring dimension."
            output.content = json.dumps(payload)
            return output

    provider = _MaterialScaffoldingProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)

    with pytest.raises(ValueError, match="candidate_prompt_scaffolding_detected"):
        generate_from_case(
            _demo_case(),
            variant_count=12,
            material_synthesis_context={
                "role_focus": "operations analyst",
                "role_context": {"business_unit": "Operations"},
                "job_description": "Reconcile operational evidence.",
                "core_task_description": "Review queue evidence.",
                "materials_hints": [
                    {"name": "orders.csv", "hint": "orders.csv"},
                ],
            },
        )


def test_candidate_material_scaffolding_ignores_harness_assigned_title(monkeypatch):
    class _HarnessTitleScaffoldingProvider(_FakeProvider):
        def generate_variant(self, prompt: str, *, context=None):
            output = super().generate_variant(prompt, context=context)
            payload = json.loads(output.content)
            synthesis_spec = _request_spec(prompt)["material_synthesis"]
            rubric_material_id = next(
                item["id"]
                for item in synthesis_spec["materials"]
                if "rubric" in item["title"].lower()
            )
            rubric_material = next(
                item for item in payload["materials"] if item["id"] == rubric_material_id
            )
            rubric_material["content"] = (
                "Queue evidence for Customer Operations contains several clean records to inspect."
            )
            output.content = json.dumps(payload)
            return output

    provider = _HarnessTitleScaffoldingProvider()
    monkeypatch.setattr("app.services.generation.get_codesign_provider", lambda **_: provider)
    case = _demo_case().model_copy(
        update={"artifacts": [{"type": "csv", "name": "rubric_reference.csv"}]}
    )

    result = generate_from_case(
        case,
        variant_count=12,
        material_synthesis_context={
            "role_focus": "operations analyst",
            "role_context": {"business_unit": "Customer Operations"},
            "job_description": "Reconcile operational evidence.",
            "core_task_description": "Review queue evidence.",
            "materials_hints": [
                {
                    "name": "rubric_reference.csv",
                    "hint": "orders.csv with queue evidence",
                }
            ],
        },
    )

    titled_material = next(
        material for material in result.synthesized_materials if "rubric" in material.title.lower()
    )
    assert "rubric" not in titled_material.content.lower()
