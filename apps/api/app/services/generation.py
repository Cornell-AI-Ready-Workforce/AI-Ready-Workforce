from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence, TypedDict

from app.providers import get_codesign_provider
from app.providers.llm_call_context import LLMCallContext
from app.schemas.task_families import GenerationResult, ModelInvocationTrace
from app.schemas.cases import (
    CaseSpec,
    Rubric,
    RubricDimension,
    TaskVariant,
)
from app.schemas.source_packs import (
    SourcePackMaterial,
)
from app.schemas.task_families import (
    TaskFamily,
)
from app.services.fluency_framework import FRAMEWORK_SCORED_KEYS
from app.services.platform_templates import EXPECTED_EVENTS, ASSESSMENT_EXPECTED_EVENTS
from app.services.case_blueprints import compile_case_blueprint

MIN_VARIANT_JACCARD_DISTANCE = 0.18
DEFAULT_LIVE_VARIANT_COUNT = 12
MIN_VARIANT_COUNT = 5
MAX_VARIANT_COUNT = 20
VARIANT_DIFFICULTY_LEVELS = ("foundation", "intermediate", "advanced", "expert", "capstone")
VARIANT_MIN_ESTIMATED_MINUTES = 5
VARIANT_MAX_ESTIMATED_MINUTES = 60
FRAMEWORK_RUBRIC_KEYS: tuple[str, ...] = FRAMEWORK_SCORED_KEYS
FRAMEWORK_RUBRIC_WEIGHTS: dict[str, float] = {key: 1.0 for key in FRAMEWORK_RUBRIC_KEYS}
RUBRIC_EVIDENCE_SIGNAL_VOCABULARY: tuple[str, ...] = tuple(
    dict.fromkeys(event.event_type for event in (*EXPECTED_EVENTS, *ASSESSMENT_EXPECTED_EVENTS))
)
RUBRIC_LEAKAGE_PHRASES = {
    "correct answer",
    "final answer",
    "exact sql",
    "gold output",
    "hidden rubric",
}
CANDIDATE_PROMPT_LEAKAGE_PHRASES = {
    "answer key",
    "calibration anchor",
    "correct answer",
    "final answer",
    "gold output",
    "ground truth",
    "hidden answer",
    "hidden error key",
    "hidden ground truth",
    "hidden_ground_truth",
    "hidden rubric",
    "hidden scoring truth",
    "hidden truth",
    "known_failure_cases",
    "primary driver",
    "primary truth",
}
# Harness scaffolding that must never appear in text a candidate reads:
# generation meta-instructions, internal difficulty/round knobs, rubric-speak.
CANDIDATE_PROMPT_SCAFFOLDING_PHRASES = {
    "answer leakage",
    "avoid leakage",
    "difficulty label",
    "difficulty level",
    "estimated_minutes",
    "core-task evidence task",
    "focus on",
    "lens:",
    "meta-instruction",
    "round_",
    "rubric",
    "scoring dimension",
    "work simulation task",
}
CANDIDATE_MATERIAL_SCAFFOLDING_PHRASES = CANDIDATE_PROMPT_SCAFFOLDING_PHRASES - {"focus on"}
HARNESS_OWNED_MATERIAL_IDS = {
    "ai_use_policy",
    "hidden_ground_truth",
    "known_failure_cases",
    "stakeholder_brief",
}
MIN_SYNTHESIZED_CONTENT_WORDS = 8
MAX_GUARD_OVERLAP_DETAIL_CHARS = 160
GROUNDING_STOPWORDS = {
    "after",
    "before",
    "candidate",
    "during",
    "first",
    "from",
    "material",
    "materials",
    "reviewer",
    "reviewers",
    "supplied",
    "synthetic",
    "that",
    "this",
    "with",
}
# Separate from GROUNDING_STOPWORDS so domain-bearing guard terms stay leak-detectable.
# The token-level exemption applies only when every non-connective token is identifier
# vocabulary. This set holds propositionally-inert function words: articles,
# coordinating conjunctions (and/or), prepositions, and the sequence connective "then".
#
# Keep claim-forming tokens out of THIS SET: copulas/auxiliaries
# (is/are/was/were/be/been/has/have/had/does/do/did/will/would/can/could/should/must),
# negation (not/no/nor), scope-asserting quantifiers/determiners
# (all/only/both/every/each/none/some/any/most), pronouns, and content verbs.
# Note the identifier pool separately admits case.title words (which lead with verbs
# like "match" or "clean" in real manifests), so the inertness argument holds for the
# connective class alone, not for every exempt n-gram; the guard's materiality rests
# on real reviewer text carrying non-pool content tokens. The preposition list is
# incident-driven, not exhaustive over the class.
SHARED_GROUNDING_CONNECTIVES = {
    "a",
    "about",
    "above",
    "across",
    "after",
    "against",
    "an",
    "along",
    "among",
    "and",
    "around",
    "as",
    "at",
    "before",
    "behind",
    "below",
    "beneath",
    "beside",
    "between",
    "beyond",
    "by",
    "during",
    "for",
    "from",
    "in",
    "inside",
    "into",
    "near",
    "of",
    "off",
    "on",
    "onto",
    "or",
    "outside",
    "over",
    "past",
    "per",
    "the",
    "then",
    "through",
    "throughout",
    "to",
    "toward",
    "towards",
    "under",
    "until",
    "upon",
    "via",
    "with",
    "within",
    "without",
}


def _normalize_tokens(text: str) -> set[str]:
    tokens = [token.strip(".,:;!?()[]{}\"'").lower() for token in text.split()]
    return {token for token in tokens if token}


def _jaccard_distance(a: str, b: str) -> float:
    ta = _normalize_tokens(a)
    tb = _normalize_tokens(b)
    if not ta and not tb:
        return 0.0
    union = ta | tb
    if not union:
        return 0.0
    overlap = ta & tb
    return 1.0 - (len(overlap) / len(union))


def _assert_variant_diversity(prompts: Iterable[str]) -> None:
    prompt_list = list(prompts)
    for i in range(len(prompt_list)):
        for j in range(i + 1, len(prompt_list)):
            distance = _jaccard_distance(prompt_list[i], prompt_list[j])
            if distance < MIN_VARIANT_JACCARD_DISTANCE:
                raise RuntimeError("variant_diversity_threshold_not_met")


def _rubric_text_parts(rubric: Rubric) -> list[str]:
    rubric_text: list[str] = [*rubric.failure_modes]
    for dimension in rubric.dimensions:
        rubric_text.extend(
            [
                dimension.anchor,
                *dimension.evaluation_points,
                *dimension.evidence_signals,
                *dimension.common_failure_modes,
                *dimension.score_bands.values(),
            ]
        )
    return rubric_text


def _rubric_leakage_hits(rubric: Rubric) -> list[str]:
    text_blob = " ".join(_rubric_text_parts(rubric)).lower()
    hits: list[str] = []
    for phrase in RUBRIC_LEAKAGE_PHRASES:
        if phrase in text_blob:
            hits.append(phrase)
    return sorted(hits)


def _assert_no_rubric_leakage(rubric: Rubric) -> None:
    if _rubric_leakage_hits(rubric):
        raise RuntimeError("rubric_leakage_detected")


def _normalized_ngrams_in_order(
    values: Iterable[str],
    *,
    size: int = 6,
) -> list[tuple[str, ...]]:
    ngrams: list[tuple[str, ...]] = []
    for value in values:
        words = re.findall(r"[a-z0-9]+", value.lower())
        ngrams.extend(tuple(words[index : index + size]) for index in range(len(words) - size + 1))
    return ngrams


def _normalized_ngrams(values: Iterable[str], *, size: int = 6) -> set[tuple[str, ...]]:
    return set(_normalized_ngrams_in_order(values, size=size))


def _normalized_short_phrases_in_order(
    values: Iterable[str],
) -> list[tuple[str, ...]]:
    phrases: list[tuple[str, ...]] = []
    for value in values:
        for chunk in re.split(r"[.!?;\n]+", value.lower()):
            words = re.findall(r"[a-z0-9]+", chunk)
            if 4 <= len(words) <= 5:
                phrases.append(tuple(words))
    return phrases


def _unexpected_text_overlap(
    left: Iterable[str],
    right: Iterable[str],
    *,
    allowed_shared_text: Iterable[str],
    allowed_identifier_tokens: set[str],
) -> tuple[str, ...] | None:
    left_values = list(left)
    right_values = list(right)
    allowed_values = list(allowed_shared_text)
    left_long = _normalized_ngrams_in_order(left_values)
    long_overlap = set(left_long) & _normalized_ngrams(right_values)
    allowed_long = _normalized_ngrams(allowed_values)
    unexpected_long = {
        ngram
        for ngram in long_overlap
        if ngram not in allowed_long
        and not set(ngram).issubset(allowed_identifier_tokens)
    }
    if unexpected_long:
        return next(ngram for ngram in left_long if ngram in unexpected_long)
    left_short = _normalized_short_phrases_in_order(left_values)
    short_overlap = set(left_short) & set(
        _normalized_short_phrases_in_order(right_values)
    )
    allowed_short = _normalized_ngrams(allowed_values, size=4) | _normalized_ngrams(
        allowed_values, size=5
    )
    unexpected_short = {
        phrase
        for phrase in short_overlap
        if phrase not in allowed_short
        and not set(phrase).issubset(allowed_identifier_tokens)
    }
    if unexpected_short:
        return next(phrase for phrase in left_short if phrase in unexpected_short)
    return None


def _guard_overlap_detail(overlap: tuple[str, ...]) -> str:
    phrase = " ".join(overlap)
    if len(phrase) > MAX_GUARD_OVERLAP_DETAIL_CHARS:
        phrase = f"{phrase[: MAX_GUARD_OVERLAP_DETAIL_CHARS - 3]}..."
    return json.dumps(phrase)


def _assert_no_cross_channel_rubric_leakage(
    candidate_visible_text: Iterable[str],
    rubric: Rubric,
    *,
    allowed_shared_text: Iterable[str],
    allowed_identifier_tokens: set[str],
) -> None:
    overlap = _unexpected_text_overlap(
        candidate_visible_text,
        _rubric_text_parts(rubric),
        allowed_shared_text=allowed_shared_text,
        allowed_identifier_tokens=allowed_identifier_tokens,
    )
    if overlap is not None:
        raise RuntimeError(
            "rubric_leakage_detected:cross_channel_verbatim_overlap:"
            f"{_guard_overlap_detail(overlap)}"
        )


def _assert_no_reviewer_grounding_leakage(
    candidate_visible_text: Iterable[str],
    reviewer_only_text: Mapping[str, Iterable[str]],
    *,
    allowed_shared_text: Iterable[str],
    allowed_identifier_tokens: set[str],
) -> None:
    candidate_values = list(candidate_visible_text)
    for field, field_values in reviewer_only_text.items():
        overlap = _unexpected_text_overlap(
            candidate_values,
            field_values,
            allowed_shared_text=allowed_shared_text,
            allowed_identifier_tokens=allowed_identifier_tokens,
        )
        if overlap is not None:
            raise ValueError(
                "candidate_prompt_leakage_detected:reviewer_grounding_overlap:"
                f"{field}:{_guard_overlap_detail(overlap)}"
            )


def _candidate_prompt_leakage_hits(text: str) -> list[str]:
    lowered = text.lower()
    return sorted(phrase for phrase in CANDIDATE_PROMPT_LEAKAGE_PHRASES if phrase in lowered)


def _assert_no_candidate_prompt_leakage(prompts: Iterable[str]) -> None:
    hits: list[str] = []
    for prompt in prompts:
        hits.extend(_candidate_prompt_leakage_hits(prompt))
    if hits:
        raise ValueError(f"candidate_prompt_leakage_detected:{','.join(sorted(set(hits)))}")


def _assert_no_candidate_prompt_scaffolding(prompts: Iterable[str]) -> None:
    hits: set[str] = set()
    for prompt in prompts:
        lowered = prompt.lower()
        hits.update(phrase for phrase in CANDIDATE_PROMPT_SCAFFOLDING_PHRASES if phrase in lowered)
    if hits:
        raise ValueError(f"candidate_prompt_scaffolding_detected:{','.join(sorted(hits))}")


def _assert_no_candidate_material_scaffolding(materials: Iterable[str]) -> None:
    hits: set[str] = set()
    for material in materials:
        lowered = material.lower()
        hits.update(
            phrase for phrase in CANDIDATE_MATERIAL_SCAFFOLDING_PHRASES if phrase in lowered
        )
    if hits:
        raise ValueError(f"candidate_prompt_scaffolding_detected:{','.join(sorted(hits))}")


def _artifact_summary(case: CaseSpec) -> str:
    artifact_types = Counter(item.get("type", "unknown") for item in case.artifacts)
    if not artifact_types:
        return "artifacts:none"
    return ", ".join(f"{artifact}:{count}" for artifact, count in sorted(artifact_types.items()))


def _source_grounding_hint(case: CaseSpec) -> str:
    artifact_types = sorted(
        {
            str(item.get("type", "")).strip()
            for item in case.artifacts
            if str(item.get("type", "")).strip()
        }
    )
    allowed_tools = [str(tool).strip() for tool in case.allowed_tools if str(tool).strip()]
    parts: list[str] = []
    if artifact_types:
        parts.append(f"Artifact types: {', '.join(artifact_types)}.")
    if allowed_tools:
        parts.append(f"Allowed tool ids: {', '.join(allowed_tools)}.")
    return " ".join(parts)


def _material_id(value: str, *, fallback: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "_", value.strip().lower())
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    return cleaned[:64] or fallback


def _material_hint_payloads(
    material_synthesis_context: Mapping[str, Any],
) -> list[dict[str, str]]:
    raw_hints = material_synthesis_context.get("materials_hints")
    if not isinstance(raw_hints, list):
        raise ValueError("material_synthesis_context_invalid:materials_hints")
    hints: list[dict[str, str]] = []
    for item in raw_hints:
        if not isinstance(item, Mapping):
            raise ValueError("material_synthesis_context_invalid:materials_hints")
        name = item.get("name")
        hint = item.get("hint")
        if (
            not isinstance(name, str)
            or not name.strip()
            or not isinstance(hint, str)
            or not hint.strip()
        ):
            raise ValueError("material_synthesis_context_invalid:materials_hints")
        hints.append({"name": name.strip(), "hint": hint.strip()})
    return hints


def _material_synthesis_specs(
    case: CaseSpec,
    material_synthesis_context: dict[str, Any],
) -> list[dict[str, str]]:
    role_focus = str(material_synthesis_context.get("role_focus") or case.title).strip()
    job_description = str(material_synthesis_context.get("job_description") or "").strip()
    core_task_work = str(
        material_synthesis_context.get("core_task_description") or case.scenario
    ).strip()
    specs: list[dict[str, str]] = [
        {
            "id": "stakeholder_brief",
            "title": "Employer intake brief",
            "artifact_name": "Employer intake brief",
            "artifact_type": "md",
            "grounding_hint": " ".join(
                part for part in (role_focus, job_description, core_task_work) if part
            ),
        }
    ]

    hints = _material_hint_payloads(material_synthesis_context)
    if len(hints) != len(case.artifacts):
        raise ValueError("material_synthesis_context_artifact_count_mismatch")
    seen_ids = set(HARNESS_OWNED_MATERIAL_IDS)
    for index, (hint, artifact) in enumerate(zip(hints, case.artifacts, strict=True)):
        raw_artifact_name = artifact.get("name")
        artifact_name = (
            raw_artifact_name.strip()
            if isinstance(raw_artifact_name, str)
            else ""
        )
        if (
            not artifact_name
            or (
                isinstance(raw_artifact_name, str)
                and any(
                    character.isspace()
                    for character in raw_artifact_name
                )
            )
            or "/" in artifact_name
            or "\\" in artifact_name
            or "." not in artifact_name
            or not artifact_name.rsplit(".", 1)[0]
            or not artifact_name.rsplit(".", 1)[1]
        ):
            raise ValueError(f"material_synthesis_artifact_name_invalid:{index + 1}")
        artifact_type = str(artifact.get("type") or "md").strip() or "md"
        base_id = _material_id(artifact_name, fallback=f"intake_material_{index + 1}")
        material_id = base_id
        suffix = 2
        while material_id in seen_ids:
            material_id = f"{base_id}_{suffix}"
            suffix += 1
        seen_ids.add(material_id)
        specs.append(
            {
                "id": material_id,
                "title": artifact_name,
                "artifact_name": artifact_name,
                "artifact_type": artifact_type,
                "grounding_hint": hint["hint"],
            }
        )
    return specs


def _synthesis_words(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", value.lower())


def _grounding_terms(values: Iterable[str]) -> set[str]:
    return {
        word
        for value in values
        for word in _synthesis_words(value)
        if len(word) >= 4 and word not in GROUNDING_STOPWORDS
    }


def _validate_grounded_synthesis_text(
    content: str,
    *,
    grounding_values: Iterable[str],
    incomplete_error: str,
    ungrounded_error: str,
) -> None:
    words = _synthesis_words(content)
    if len(words) < MIN_SYNTHESIZED_CONTENT_WORDS:
        raise ValueError(incomplete_error)
    expected_terms = _grounding_terms(grounding_values)
    if expected_terms and expected_terms.isdisjoint(words):
        raise ValueError(ungrounded_error)


def _validate_synthesized_materials(
    payload: dict,
    *,
    material_specs: list[dict[str, str]],
) -> list[SourcePackMaterial]:
    raw_materials = payload.get("materials")
    if not isinstance(raw_materials, list) or not raw_materials:
        raise ValueError("material_synthesis_missing:materials")

    by_id: dict[str, str] = {}
    for index, raw_material in enumerate(raw_materials):
        if not isinstance(raw_material, dict):
            raise ValueError(f"material_synthesis_invalid_json:material_{index}_not_an_object")
        raw_material_id = raw_material.get("id")
        material_id = raw_material_id.strip() if isinstance(raw_material_id, str) else ""
        if not material_id:
            raise ValueError(f"material_synthesis_incomplete:material_{index}:id")
        if material_id in by_id:
            raise ValueError(f"material_synthesis_duplicate:{material_id}")
        raw_content = raw_material.get("content")
        content = raw_content.strip() if isinstance(raw_content, str) else ""
        if not content:
            raise ValueError(f"material_synthesis_incomplete:{material_id}:content")
        by_id[material_id] = content

    expected_ids = {spec["id"] for spec in material_specs}
    for material_id in by_id:
        if material_id not in expected_ids:
            raise ValueError(f"material_synthesis_unexpected:{material_id}")
    for material_id in (spec["id"] for spec in material_specs):
        if material_id not in by_id:
            raise ValueError(f"material_synthesis_missing:{material_id}")
    for spec in material_specs:
        material_id = spec["id"]
        _validate_grounded_synthesis_text(
            by_id[material_id],
            grounding_values=spec.values(),
            incomplete_error=f"material_synthesis_incomplete:{material_id}:content",
            ungrounded_error=f"material_synthesis_ungrounded:{material_id}",
        )

    raw_hidden_ground_truth = payload.get("hidden_ground_truth")
    hidden_ground_truth = (
        raw_hidden_ground_truth.strip() if isinstance(raw_hidden_ground_truth, str) else ""
    )
    if not hidden_ground_truth:
        error = (
            "material_synthesis_missing:hidden_ground_truth"
            if raw_hidden_ground_truth is None
            else "material_synthesis_incomplete:hidden_ground_truth"
        )
        raise ValueError(error)
    raw_failure_cases = payload.get("known_failure_cases")
    if not isinstance(raw_failure_cases, list) or not raw_failure_cases:
        raise ValueError("material_synthesis_missing:known_failure_cases")
    if any(not isinstance(item, str) or not item.strip() for item in raw_failure_cases):
        raise ValueError("material_synthesis_incomplete:known_failure_cases")
    failure_cases = [item.strip() for item in raw_failure_cases]
    all_grounding_values = [value for spec in material_specs for value in spec.values()]
    _validate_grounded_synthesis_text(
        hidden_ground_truth,
        grounding_values=all_grounding_values,
        incomplete_error="material_synthesis_incomplete:hidden_ground_truth",
        ungrounded_error="material_synthesis_ungrounded:hidden_ground_truth",
    )
    for failure_case in failure_cases:
        _validate_grounded_synthesis_text(
            failure_case,
            grounding_values=all_grounding_values,
            incomplete_error="material_synthesis_incomplete:known_failure_cases",
            ungrounded_error="material_synthesis_ungrounded:known_failure_cases",
        )

    synthesized: list[SourcePackMaterial] = []
    for spec in material_specs:
        synthesized.append(
            SourcePackMaterial(
                id=spec["id"],
                title=spec["title"],
                content=by_id[spec["id"]],
                metadata={
                    "candidate_visible": True,
                    "source": "worker_codesign_synthesis",
                    "artifact_name": spec["artifact_name"],
                    "artifact_type": spec["artifact_type"],
                },
            )
        )
    synthesized.extend(
        [
            SourcePackMaterial(
                id="hidden_ground_truth",
                title="Reviewer-only grounding notes",
                content=hidden_ground_truth,
                metadata={
                    "candidate_visible": False,
                    "visibility": "staff_only",
                    "source": "worker_codesign_synthesis",
                },
            ),
            SourcePackMaterial(
                id="known_failure_cases",
                title="Known failure cases",
                content="\n".join(f"- {item}" for item in failure_cases),
                metadata={
                    "candidate_visible": False,
                    "visibility": "staff_and_reviewer",
                    "source": "worker_codesign_synthesis",
                    "failure_cases": failure_cases,
                },
            ),
        ]
    )
    return synthesized


def _grounding_coverage_score(case: CaseSpec, prompts: list[str]) -> float:
    checks: list[bool] = []
    lower_prompts = " ".join(prompts).lower()
    prompt_words = set(_synthesis_words(lower_prompts))
    for artifact in case.artifacts:
        artifact_type = str(artifact.get("type", "")).strip().lower()
        artifact_name_terms = _grounding_terms(
            [str(artifact.get("name", ""))]
        )
        artifact_terms = artifact_name_terms or _grounding_terms(
            [str(artifact.get("description", ""))]
        )
        if artifact_type or artifact_terms:
            checks.append(
                bool(artifact_type and artifact_type in lower_prompts)
                or bool(artifact_terms & prompt_words)
            )
    for tool in case.allowed_tools:
        raw = str(tool).strip().lower()
        spaced = raw.replace("_", " ")
        if raw:
            tool_terms = _grounding_terms([raw, spaced]) - {"workspace"}
            if raw == "copilot":
                tool_terms.update({"ai", "assistant"})
            checks.append(
                raw in lower_prompts
                or spaced in lower_prompts
                or bool(tool_terms & prompt_words)
            )
    if not checks:
        return 1.0
    return round(sum(1 for hit in checks if hit) / len(checks), 3)


def _resolve_variant_count(
    variant_count: int | None,
    *,
    minimum: int = MIN_VARIANT_COUNT,
) -> int:
    if variant_count is None:
        return DEFAULT_LIVE_VARIANT_COUNT
    if variant_count < minimum or variant_count > MAX_VARIANT_COUNT:
        raise ValueError(f"variant_count_out_of_range:{variant_count}")
    return variant_count


def _variant_request_prompt(
    case: CaseSpec,
    *,
    blueprint: Any,
    artifact_summary: str,
    source_grounding_hint: str,
    variant_count: int,
    memory_context: str | None,
    material_synthesis_context: dict[str, Any] | None,
    material_specs: list[dict[str, str]],
) -> str:
    candidate_prompt_scaffolding_phrases = ", ".join(
        f'"{phrase}"' for phrase in sorted(CANDIDATE_PROMPT_SCAFFOLDING_PHRASES)
    )
    candidate_material_scaffolding_phrases = ", ".join(
        f'"{phrase}"' for phrase in sorted(CANDIDATE_MATERIAL_SCAFFOLDING_PHRASES)
    )
    candidate_scaffolding_instruction = (
        "Candidate-facing variant prompts must not contain any of these coaching phrases: "
        f"{candidate_prompt_scaffolding_phrases}. "
        "Candidate material bodies must not contain any of these coaching phrases: "
        f"{candidate_material_scaffolding_phrases}.\n"
        "These bans apply to the prose you write inside prompt and content strings, never to the JSON field "
        "names in the response schema.\n"
    )
    request_spec = {
        "variant_count": variant_count,
        "skills": blueprint.skill_plan,
        "difficulty_levels": list(VARIANT_DIFFICULTY_LEVELS),
        "estimated_minutes_range": [VARIANT_MIN_ESTIMATED_MINUTES, VARIANT_MAX_ESTIMATED_MINUTES],
        "artifact_types": sorted(
            {str(item.get("type", "")).strip() for item in case.artifacts if str(item.get("type", "")).strip()}
        ),
        "tool_ids": blueprint.tool_ids,
    }
    material_instruction = ""
    response_schema = (
        '{"variants": [{"prompt": str, "skill": str, "difficulty_level": str, '
        '"estimated_minutes": int}, ...]}'
    )
    if material_synthesis_context is not None:
        request_spec["material_synthesis"] = {
            "role_focus": str(material_synthesis_context.get("role_focus") or "").strip(),
            "role_context": material_synthesis_context.get("role_context")
            if isinstance(material_synthesis_context.get("role_context"), dict)
            else {},
            "job_description": str(material_synthesis_context.get("job_description") or "").strip(),
            "core_task_description": str(
                material_synthesis_context.get("core_task_description") or ""
            ).strip(),
            "materials_hints": _material_hint_payloads(
                material_synthesis_context
            ),
            "materials": material_specs,
        }
        material_instruction = (
            "Also synthesize the source-pack bodies named in material_synthesis.materials. Return exactly one "
            "entry per harness-assigned id; author content only, never ids, visibility, or placeholder metadata. "
            "Ground every candidate material plus hidden_ground_truth and known_failure_cases in the supplied role "
            "context, core-task work, and material hints. Every known_failure_cases entry and hidden_ground_truth "
            "must reference at least one synthesized material by its title or id. Candidate materials must contain "
            "evidence to inspect, not an answer, scoring guidance, reviewer notes, or rubric language. "
            "Write hidden_ground_truth and known_failure_cases as reviewer-only text in their own words. "
            "Do not reuse any complete 4-5-word sentence fragment or any run of 6 or more consecutive words from "
            "candidate materials or variant prompts, except wording drawn from the supplied case title/scenario, "
            "role focus/context, job and core-task descriptions, material hints, source-grounding hint, approved "
            "artifact references, or material specification fields (including the material titles and ids required "
            "above); reuse such supplied wording verbatim, and when naming several materials, give their titles/ids "
            "as a comma-separated list.\n"
        )
        response_schema = (
            '{"variants": [{"prompt": str, "skill": str, "difficulty_level": str, '
            '"estimated_minutes": int}, ...], "materials": [{"id": str, "content": str}, ...], '
            '"hidden_ground_truth": str, "known_failure_cases": [str, ...]}'
        )
    design_angles = "; ".join(blueprint.objective_plan)
    return (
        (f"Retrieved memory context:\n{memory_context[:3000]}\n\n" if memory_context else "")
        + "You are designing candidate-facing task briefs for a core-task work-sample assessment.\n"
        + f"Case title: {case.title}\n"
        + f"Scenario: {case.scenario}\n"
        + f"Artifacts: {artifact_summary}\n"
        + f"Artifact refs: {', '.join(blueprint.artifact_refs) or 'none named'}\n"
        + f"Workspace tools: {', '.join(blueprint.tool_ids) or 'none'}\n"
        + (f"{source_grounding_hint}\n" if source_grounding_hint else "")
        + f"Design angles to spread across the set: {design_angles}\n"
        + f"REQUEST_SPEC_JSON: {json.dumps(request_spec, sort_keys=True)}\n"
        + "Write the exact number of briefs in variant_count. Each brief is the complete text one candidate "
        + "reads to start working: 2-4 sentences of plain professional language that set the situation, name "
        + "at least one approved artifact or workspace tool naturally, and state what to hand in.\n"
        + "Name artifacts by filename. Refer to workspace tools in plain language by their full names "
        + "(the SQL workspace, the dashboard workspace) — never internal ids with underscores — and make "
        + "sure every tool in tool_ids is named in at least one brief.\n"
        + "When a brief names a deliverable, reference it only in the <deliverable_id>.<ext> filename "
        + "form, for example example_output.csv, and never as a bare internal deliverable id.\n"
        + "The briefs must be clearly distinct from each other: vary the situation emphasis, the evidence "
        + "asked for, and the audience. Order them roughly easiest first.\n"
        + candidate_scaffolding_instruction
        + "The brief text is candidate-visible: never include meta-instructions, difficulty labels, round "
        + "numbers, scoring or rubric language, phrases about leakage, or anything addressed to the "
        + "assessment designer rather than the candidate. Do not embed answers, expected findings, or "
        + "conclusions in the brief.\n"
        + "Choose skill from skills, difficulty_level from difficulty_levels, and estimated_minutes inside "
        + "estimated_minutes_range for each brief; difficulty and duration should reflect the actual scope of "
        + "the brief, not a formula.\n"
        + material_instruction
        + f"Return exactly one valid JSON object, no markdown or code fences: {response_schema}"
    )


def _parse_variant_payload(content: str) -> dict:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    start = cleaned.find("{")
    if start < 0:
        raise RuntimeError("variant_generation_invalid_json:no_object_found")
    try:
        parsed, _ = json.JSONDecoder().raw_decode(cleaned[start:])
    except json.JSONDecodeError as exc:
        raise RuntimeError("variant_generation_invalid_json:decode_error") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("variant_generation_invalid_json:not_an_object")
    return parsed


def _validate_variant_specs(
    payload: dict,
    *,
    expected_count: int,
    allowed_skills: list[str] | None,
) -> list[dict[str, Any]]:
    raw_variants = payload.get("variants")
    if not isinstance(raw_variants, list):
        raise RuntimeError("variant_generation_invalid_json:variants_missing")
    if len(raw_variants) != expected_count:
        raise RuntimeError(f"variant_count_mismatch:expected_{expected_count}_got_{len(raw_variants)}")
    allowed = set(allowed_skills) if allowed_skills is not None else None
    specs: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_variants):
        if not isinstance(item, dict):
            raise RuntimeError(f"variant_generation_invalid_json:variant_{idx}_not_an_object")
        prompt = str(item.get("prompt", "")).strip()
        if not prompt:
            raise RuntimeError(f"variant_prompt_empty:{idx}")
        skill = str(item.get("skill", "")).strip()
        if not skill or (allowed is not None and skill not in allowed):
            raise RuntimeError(f"variant_skill_invalid:{idx}:{skill}")
        difficulty = str(item.get("difficulty_level", "")).strip()
        if difficulty not in VARIANT_DIFFICULTY_LEVELS:
            raise RuntimeError(f"variant_difficulty_invalid:{idx}:{difficulty}")
        minutes = item.get("estimated_minutes")
        if (
            not isinstance(minutes, int)
            or isinstance(minutes, bool)
            or not (VARIANT_MIN_ESTIMATED_MINUTES <= minutes <= VARIANT_MAX_ESTIMATED_MINUTES)
        ):
            raise RuntimeError(f"variant_minutes_out_of_range:{idx}:{minutes}")
        specs.append(
            {
                "prompt": prompt,
                "skill": skill,
                "difficulty_level": difficulty,
                "estimated_minutes": minutes,
            }
        )
    return specs


def _rubric_request_prompt(
    case: CaseSpec,
    *,
    blueprint: Any,
    source_grounding_hint: str,
    memory_context: str | None,
    material_synthesis_context: dict[str, Any] | None = None,
    synthesized_materials: list[SourcePackMaterial] | None = None,
) -> str:
    role_summary = case.title
    role_context_details: dict[str, Any] = {}
    if material_synthesis_context is not None:
        role_context = material_synthesis_context.get("role_context")
        role_context = role_context if isinstance(role_context, dict) else {}
        role_context_details = {
            "role_focus": str(material_synthesis_context.get("role_focus") or case.title).strip(),
            "role_context": role_context,
            "job_description": str(
                material_synthesis_context.get("job_description") or case.scenario
            ).strip(),
            "core_task_description": str(
                material_synthesis_context.get("core_task_description") or case.scenario
            ).strip(),
            "materials_hints": _material_hint_payloads(
                material_synthesis_context
            ),
        }
        role_summary = " — ".join(
            str(value).strip()
            for value in (
                role_context_details["role_focus"],
                role_context.get("business_unit"),
                role_context.get("role_level"),
            )
            if value is not None and str(value).strip()
        )
    task_summary = {
        "title": case.title,
        "scenario": case.scenario,
        "skills": blueprint.skill_plan,
        "tool_ids": blueprint.tool_ids,
        "deliverables": blueprint.deliverable_types,
        "artifact_refs": blueprint.artifact_refs,
    }
    request_spec = {
        "required_keys": list(FRAMEWORK_RUBRIC_KEYS),
        "evidence_signal_vocabulary": list(RUBRIC_EVIDENCE_SIGNAL_VOCABULARY),
        "role_summary": role_summary,
        "task_summary": task_summary,
    }
    synthesized_context = [
        {
            "id": material.id,
            "title": material.title,
            "candidate_visible": material.metadata.get("candidate_visible") is True,
            "content": material.content,
        }
        for material in (synthesized_materials or [])
    ]
    return (
        (f"Retrieved memory context:\n{memory_context[:3000]}\n\n" if memory_context else "")
        + "You are authoring a role-tailored evaluator rubric for a core-task work-sample assessment.\n"
        + f"Case title: {case.title}\n"
        + f"Scenario: {case.scenario}\n"
        + f"Skill plan: {', '.join(blueprint.skill_plan) or 'none'}\n"
        + f"Workspace tools: {', '.join(blueprint.tool_ids) or 'none'}\n"
        + f"Deliverables: {', '.join(blueprint.deliverable_types) or 'written response'}\n"
        + f"Artifact refs: {', '.join(blueprint.artifact_refs) or 'none named'}\n"
        + (f"{source_grounding_hint}\n" if source_grounding_hint else "")
        + (
            f"Role context JSON: {json.dumps(role_context_details, sort_keys=True)}\n"
            if role_context_details
            else ""
        )
        + (
            f"Synthesized source-pack context JSON: {json.dumps(synthesized_context, sort_keys=True)}\n"
            if synthesized_context
            else ""
        )
        + f"RUBRIC_REQUEST_SPEC_JSON: {json.dumps(request_spec, sort_keys=True)}\n"
        + "Return exactly the required five dimensions, one per required key. Author only anchor, "
        + "evaluation_points, evidence_signals, common_failure_modes, and score_bands. Do not emit or choose "
        + "weights or score roles; the harness assigns them. Use only evidence signals from the supplied vocabulary. "
        + "Write rubric evaluation points and descriptors in the reviewer's own words. Do not reuse any complete "
        + "4-5-word sentence fragment or any run of 6 or more consecutive words from the separately generated "
        + "candidate-facing variant prompts or from candidate-visible materials in the Synthesized source-pack "
        + "context JSON. Referring to deliverables and materials by their short names/ids is allowed; when naming "
        + "several, give their short names/ids as a comma-separated list.\n"
        + "Every dimension needs non-empty depth lists and score-band anchors at 1 and 5. Keep reviewer-only "
        + "grounding out of candidate-visible prose and do not disclose an answer key or hidden scoring content.\n"
        + 'Return exactly one valid JSON object, no markdown or code fences: {"dimensions": [{"key": str, '
        + '"anchor": str, "evaluation_points": [str, ...], "evidence_signals": [str, ...], '
        + '"common_failure_modes": [str, ...], "score_bands": {"1": str, "5": str}}, ...], '
        + '"failure_modes": [str, ...]}'
    )


def _parse_rubric_payload(content: str) -> dict:
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned).strip()
    start = cleaned.find("{")
    if start < 0:
        raise RuntimeError("rubric_generation_invalid_json:no_object_found")
    try:
        parsed, _ = json.JSONDecoder().raw_decode(cleaned[start:])
    except json.JSONDecodeError as exc:
        raise RuntimeError("rubric_generation_invalid_json:decode_error") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("rubric_generation_invalid_json:not_an_object")
    return parsed


def _non_empty_rubric_strings(value: object, *, key: str, field: str) -> list[str]:
    if not isinstance(value, list) or not value:
        raise RuntimeError(f"rubric_dimension_incomplete:{key}:{field}")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise RuntimeError(f"rubric_dimension_incomplete:{key}:{field}")
    return [item.strip() for item in value]


def _validate_rubric_dimensions(payload: dict) -> list[RubricDimension]:
    raw_dimensions = payload.get("dimensions")
    if not isinstance(raw_dimensions, list):
        raise RuntimeError("rubric_generation_invalid_json:dimensions_missing")

    dimensions_by_key: dict[str, dict[str, Any]] = {}
    for index, raw_dimension in enumerate(raw_dimensions):
        if not isinstance(raw_dimension, dict):
            raise RuntimeError(f"rubric_generation_invalid_json:dimension_{index}_not_an_object")
        raw_key = raw_dimension.get("key")
        key = raw_key.strip() if isinstance(raw_key, str) else ""
        if not key:
            raise RuntimeError(f"rubric_dimension_incomplete:{index}:key")
        if key in dimensions_by_key:
            raise RuntimeError(f"rubric_dimension_duplicate:{key}")
        dimensions_by_key[key] = raw_dimension

    for key in dimensions_by_key:
        if key not in FRAMEWORK_RUBRIC_KEYS:
            raise RuntimeError(f"rubric_dimension_unexpected:{key}")
    for key in FRAMEWORK_RUBRIC_KEYS:
        if key not in dimensions_by_key:
            raise RuntimeError(f"rubric_dimension_missing:{key}")

    dimensions: list[RubricDimension] = []
    for key in FRAMEWORK_RUBRIC_KEYS:
        raw_dimension = dimensions_by_key[key]
        raw_anchor = raw_dimension.get("anchor")
        anchor = raw_anchor.strip() if isinstance(raw_anchor, str) else ""
        if not anchor:
            raise RuntimeError(f"rubric_dimension_incomplete:{key}:anchor")
        evaluation_points = _non_empty_rubric_strings(
            raw_dimension.get("evaluation_points"), key=key, field="evaluation_points"
        )
        evidence_signals = _non_empty_rubric_strings(
            raw_dimension.get("evidence_signals"), key=key, field="evidence_signals"
        )
        if any(signal not in RUBRIC_EVIDENCE_SIGNAL_VOCABULARY for signal in evidence_signals):
            raise RuntimeError(f"rubric_dimension_incomplete:{key}:evidence_signals")
        common_failure_modes = _non_empty_rubric_strings(
            raw_dimension.get("common_failure_modes"), key=key, field="common_failure_modes"
        )
        raw_score_bands = raw_dimension.get("score_bands")
        if not isinstance(raw_score_bands, dict) or not raw_score_bands:
            raise RuntimeError(f"rubric_dimension_incomplete:{key}:score_bands")
        score_bands: dict[str, str] = {}
        for raw_band, raw_anchor in raw_score_bands.items():
            if not isinstance(raw_band, str):
                raise RuntimeError(f"rubric_score_band_invalid:{key}:{raw_band}")
            band = raw_band
            if band not in {"1", "2", "3", "4", "5"}:
                raise RuntimeError(f"rubric_score_band_invalid:{key}:{band}")
            band_anchor = raw_anchor.strip() if isinstance(raw_anchor, str) else ""
            if not band_anchor:
                raise RuntimeError(f"rubric_score_band_invalid:{key}:{band}")
            score_bands[band] = band_anchor
        for required_band in ("1", "5"):
            if required_band not in score_bands:
                raise RuntimeError(f"rubric_score_band_invalid:{key}:{required_band}")
        dimensions.append(
            RubricDimension(
                key=key,
                anchor=anchor,
                weight=FRAMEWORK_RUBRIC_WEIGHTS.get(key, 1.0),
                score_role="primary",
                evaluation_points=evaluation_points,
                evidence_signals=evidence_signals,
                common_failure_modes=common_failure_modes,
                score_bands=score_bands,
            )
        )
    return dimensions


def _validate_rubric_failure_modes(payload: dict) -> list[str]:
    value = payload.get("failure_modes")
    if not isinstance(value, list) or not value:
        raise RuntimeError("rubric_generation_invalid_json:failure_modes_missing")
    if any(not isinstance(item, str) or not item.strip() for item in value):
        raise RuntimeError("rubric_generation_invalid_json:failure_modes_invalid")
    return [item.strip() for item in value]


class _ValidatedRubricPayload(TypedDict):
    dimensions: list[RubricDimension]
    failure_modes: list[str]


def validate_authored_content_structure(
    authored_content: object,
    *,
    attempt_keys: list[str],
    variant_count: int,
    allowed_skills: list[str] | None,
) -> tuple[
    list[tuple[str | None, list[dict[str, Any]]]],
    _ValidatedRubricPayload,
]:
    """Validate the inline authored payload with the model-output validators."""
    if not isinstance(authored_content, dict):
        raise ValueError("authored_content_invalid:mapping_required")
    if any(not isinstance(key, str) for key in authored_content):
        raise ValueError("authored_content_invalid:string_keys_required")
    unexpected = sorted(set(authored_content) - {"attempts", "rubric"})
    if unexpected:
        raise ValueError(
            "authored_content_unexpected:" + ",".join(unexpected)
        )
    raw_attempts = authored_content.get("attempts")
    if not isinstance(raw_attempts, dict):
        raise ValueError("authored_content_invalid:attempts_mapping_required")
    expected_keys = list(attempt_keys)
    actual_keys = sorted(str(key) for key in raw_attempts)
    if set(raw_attempts) != set(expected_keys):
        raise ValueError(
            "authored_content_attempts_mismatch:"
            f"expected={','.join(expected_keys)}:"
            f"got={','.join(actual_keys)}"
        )
    try:
        variant_specs_by_attempt: list[
            tuple[str | None, list[dict[str, Any]]]
        ] = []
        for attempt_key in expected_keys:
            attempt_payload = raw_attempts[attempt_key]
            if not isinstance(attempt_payload, dict):
                raise ValueError(
                    f"authored_content_attempt_invalid:{attempt_key}"
                )
            unexpected_attempt_fields = sorted(
                set(attempt_payload) - {"variants", "artifact_refs"}
            )
            if unexpected_attempt_fields:
                raise ValueError(
                    f"authored_content_attempt_unexpected:{attempt_key}:"
                    + ",".join(unexpected_attempt_fields)
                )
            raw_artifact_refs = attempt_payload.get("artifact_refs")
            if raw_artifact_refs is None:
                artifact_refs: list[str] | None = None
            elif (
                not isinstance(raw_artifact_refs, list)
                or any(
                    not isinstance(reference, str) or not reference.strip()
                    for reference in raw_artifact_refs
                )
            ):
                raise ValueError(
                    f"authored_content_artifact_refs_invalid:{attempt_key}"
                )
            else:
                artifact_refs = [reference.strip() for reference in raw_artifact_refs]
                if len(set(artifact_refs)) != len(artifact_refs):
                    raise ValueError(
                        f"authored_content_artifact_refs_duplicate:{attempt_key}"
                    )
            variant_specs = _validate_variant_specs(
                attempt_payload,
                expected_count=variant_count,
                allowed_skills=allowed_skills,
            )
            if artifact_refs is not None:
                for variant_spec in variant_specs:
                    variant_spec["artifact_refs"] = artifact_refs
            variant_specs_by_attempt.append(
                (
                    attempt_key,
                    variant_specs,
                )
            )
        raw_rubric_payload = authored_content.get("rubric")
        if not isinstance(raw_rubric_payload, dict):
            raise ValueError("authored_content_invalid:rubric_mapping_required")
        rubric_payload: _ValidatedRubricPayload = {
            "dimensions": _validate_rubric_dimensions(raw_rubric_payload),
            "failure_modes": _validate_rubric_failure_modes(
                raw_rubric_payload
            ),
        }
    except RuntimeError as exc:
        detail = str(exc)
        if (
            detail.startswith("variant_skill_invalid:")
            and allowed_skills is not None
        ):
            detail = (
                f"{detail}:allowed="
                + ",".join(sorted(set(allowed_skills)))
            )
        raise ValueError(detail) from exc
    return variant_specs_by_attempt, rubric_payload


class AuthoredContentValidationError(ValueError):
    """Static authored content failed the shared generation validators."""


@dataclass(frozen=True)
class _ValidatedCandidateContent:
    variants: list[TaskVariant]
    variant_prompts: list[str]
    candidate_text: list[str]
    shared_grounding_text: list[str]
    allowed_identifier_tokens: set[str]
    attempt_variant_ids: dict[str, list[str]]


def _build_validated_candidate_content(
    case: CaseSpec,
    *,
    blueprint: Any,
    variant_specs_by_attempt: Sequence[
        tuple[str | None, list[dict[str, Any]]]
    ],
    material_synthesis_context: dict[str, Any] | None,
    material_specs: list[dict[str, str]],
    synthesized_materials: list[SourcePackMaterial],
) -> _ValidatedCandidateContent:
    variants: list[TaskVariant] = []
    attempt_variant_ids: dict[str, list[str]] = {}
    for attempt_key, variant_specs in variant_specs_by_attempt:
        attempt_variants: list[TaskVariant] = []
        for idx, spec in enumerate(variant_specs):
            flat_idx = len(variants) + idx
            attempt_variants.append(
                TaskVariant(
                    prompt=spec["prompt"],
                    skill=spec["skill"],
                    difficulty_level=spec["difficulty_level"],
                    # Internal session-round routing metadata; never candidate text.
                    round_hint=f"round_{(flat_idx % 3) + 1}",
                    estimated_minutes=spec["estimated_minutes"],
                    deliverables=blueprint.deliverable_types
                    or ["analysis_summary"],
                    artifact_refs=spec.get("artifact_refs", blueprint.artifact_refs),
                )
            )
        variants.extend(attempt_variants)
        if attempt_key is not None:
            attempt_variant_ids[attempt_key] = [
                str(variant.id) for variant in attempt_variants
            ]

    _assert_variant_diversity(variant.prompt for variant in variants)
    variant_prompts = [variant.prompt for variant in variants]
    candidate_material_text = [
        f"{material.title}\n{material.content}"
        for material in synthesized_materials
        if material.metadata.get("candidate_visible") is True
    ]
    candidate_material_content = [
        material.content
        for material in synthesized_materials
        if material.metadata.get("candidate_visible") is True
    ]
    candidate_text = [*variant_prompts, *candidate_material_text]
    source_grounding_hint = _source_grounding_hint(case)
    shared_grounding_text = [
        case.title,
        case.scenario,
        source_grounding_hint,
        json.dumps(material_synthesis_context or {}, sort_keys=True),
        *(str(value) for value in (material_synthesis_context or {}).values()),
        f"{str((material_synthesis_context or {}).get('role_focus') or '').strip()} work",
        *blueprint.artifact_refs,
        ", ".join(blueprint.artifact_refs),
        *(value for spec in material_specs for value in spec.values()),
    ]
    allowed_identifier_text = [
        case.title,
        *(
            artifact_ref
            for artifact_ref in blueprint.artifact_refs
            if not any(character.isspace() for character in artifact_ref)
        ),
        *(
            spec[field]
            for spec in material_specs
            for field in ("id", "title", "artifact_name", "artifact_type")
        ),
    ]
    allowed_identifier_tokens = {
        token
        for value in allowed_identifier_text
        for token in _synthesis_words(value)
    } | SHARED_GROUNDING_CONNECTIVES
    _assert_no_candidate_prompt_leakage(candidate_text)
    _assert_no_candidate_prompt_scaffolding(variant_prompts)
    _assert_no_candidate_material_scaffolding(candidate_material_content)
    _assert_no_reviewer_grounding_leakage(
        candidate_text,
        {
            material.id: [material.content]
            for material in synthesized_materials
            if material.metadata.get("candidate_visible") is not True
        },
        allowed_shared_text=shared_grounding_text,
        allowed_identifier_tokens=allowed_identifier_tokens,
    )
    return _ValidatedCandidateContent(
        variants=variants,
        variant_prompts=variant_prompts,
        candidate_text=candidate_text,
        shared_grounding_text=shared_grounding_text,
        allowed_identifier_tokens=allowed_identifier_tokens,
        attempt_variant_ids=attempt_variant_ids,
    )


def _build_rubric_from_validated_payload(
    rubric_payload: _ValidatedRubricPayload,
    *,
    candidate_content: _ValidatedCandidateContent,
) -> Rubric:
    rubric = Rubric(
        dimensions=rubric_payload["dimensions"],
        failure_modes=rubric_payload["failure_modes"],
    )
    _assert_no_rubric_leakage(rubric)
    _assert_no_cross_channel_rubric_leakage(
        candidate_content.candidate_text,
        rubric,
        allowed_shared_text=candidate_content.shared_grounding_text,
        allowed_identifier_tokens=(
            candidate_content.allowed_identifier_tokens
        ),
    )
    return rubric


def _build_validated_rubric(
    rubric_payload: dict,
    *,
    candidate_content: _ValidatedCandidateContent,
) -> Rubric:
    return _build_rubric_from_validated_payload(
        {
            "dimensions": _validate_rubric_dimensions(rubric_payload),
            "failure_modes": _validate_rubric_failure_modes(rubric_payload),
        },
        candidate_content=candidate_content,
    )


def _build_generation_result(
    case: CaseSpec,
    *,
    blueprint: Any,
    candidate_content: _ValidatedCandidateContent,
    rubric: Rubric,
    synthesized_materials: list[SourcePackMaterial],
    material_synthesis_passed: bool,
    model_trace: ModelInvocationTrace | None,
    rubric_model_trace: ModelInvocationTrace | None,
) -> GenerationResult:
    leakage_rule_hits = _rubric_leakage_hits(rubric)
    diagnostics: dict[str, Any] = {
        "diversity_passed": True,
        "diversity_fail_reason": None,
        "rubric_leakage_detected": len(leakage_rule_hits) > 0,
        "leakage_rule_hits": leakage_rule_hits,
        "grounding_coverage_score": _grounding_coverage_score(
            case,
            candidate_content.variant_prompts,
        ),
        "blueprint_summary": blueprint.summary().model_dump(mode="json"),
        "bundle_template_id": blueprint.template_id,
        "material_synthesis_passed": material_synthesis_passed,
    }
    if rubric_model_trace is not None:
        diagnostics["rubric_model_trace"] = rubric_model_trace.model_dump(
            mode="json"
        )
    if candidate_content.attempt_variant_ids:
        diagnostics["authored_attempt_variant_ids"] = (
            candidate_content.attempt_variant_ids
        )
    task_family = TaskFamily(
        case_id=case.id,
        variants=candidate_content.variants,
        rubric_id=rubric.id,
        generation_diagnostics=diagnostics,
    )
    return GenerationResult(
        task_family=task_family,
        rubric=rubric,
        model_trace=model_trace,
        synthesized_materials=synthesized_materials,
    )


def generate_from_authored_case(
    case: CaseSpec,
    *,
    authored_content: object,
    attempt_keys: list[str],
    variant_count: int | None = None,
) -> GenerationResult:
    """Mint static authored briefs and rubric without resolving a provider."""
    try:
        blueprint = compile_case_blueprint(case)
        if blueprint.validation_errors:
            raise ValueError("; ".join(blueprint.validation_errors))
        resolved_variant_count = _resolve_variant_count(variant_count, minimum=1)
        variant_specs_by_attempt, rubric_payload = (
            validate_authored_content_structure(
                authored_content,
                attempt_keys=attempt_keys,
                variant_count=resolved_variant_count,
                allowed_skills=blueprint.skill_plan,
            )
        )
        candidate_content = _build_validated_candidate_content(
            case,
            blueprint=blueprint,
            variant_specs_by_attempt=variant_specs_by_attempt,
            material_synthesis_context=None,
            material_specs=[],
            synthesized_materials=[],
        )
        rubric = _build_rubric_from_validated_payload(
            rubric_payload,
            candidate_content=candidate_content,
        )
        return _build_generation_result(
            case,
            blueprint=blueprint,
            candidate_content=candidate_content,
            rubric=rubric,
            synthesized_materials=[],
            material_synthesis_passed=False,
            model_trace=None,
            rubric_model_trace=None,
        )
    except AuthoredContentValidationError:
        raise
    except (RuntimeError, ValueError) as exc:
        raise AuthoredContentValidationError(str(exc)) from exc


def generate_from_case(
    case: CaseSpec,
    *,
    variant_count: int | None = None,
    model_override: str | None = None,
    reasoning_effort: str | None = None,
    thinking_budget_tokens: int | None = None,
    max_retries: int | None = None,
    request_timeout_seconds: float | None = None,
    memory_context: str | None = None,
    job_id: str | None = None,
    material_synthesis_context: dict[str, Any] | None = None,
) -> GenerationResult:
    provider = get_codesign_provider(
        tenant_id=case.tenant_id,
        model_override=model_override,
        reasoning_effort=reasoning_effort,
        thinking_budget_tokens=thinking_budget_tokens,
        max_retries=max_retries,
        request_timeout_seconds=request_timeout_seconds,
    )
    llm_context = LLMCallContext(
        tenant_id=case.tenant_id,
        purpose="generate_variant_briefs",
        job_id=job_id,
        case_id=str(case.id),
        case_version=case.version,
    )
    blueprint = compile_case_blueprint(case)
    if blueprint.validation_errors:
        raise ValueError("; ".join(blueprint.validation_errors))
    artifact_summary = _artifact_summary(case)
    source_grounding_hint = _source_grounding_hint(case)
    material_specs = (
        _material_synthesis_specs(case, material_synthesis_context)
        if material_synthesis_context is not None
        else []
    )

    resolved_variant_count = _resolve_variant_count(variant_count)
    request_prompt = _variant_request_prompt(
        case,
        blueprint=blueprint,
        artifact_summary=artifact_summary,
        source_grounding_hint=source_grounding_hint,
        variant_count=resolved_variant_count,
        memory_context=memory_context,
        material_synthesis_context=material_synthesis_context,
        material_specs=material_specs,
    )
    output = provider.generate_variant(request_prompt, context=llm_context)
    payload = _parse_variant_payload(output.content)
    variant_specs = _validate_variant_specs(
        payload,
        expected_count=resolved_variant_count,
        allowed_skills=blueprint.skill_plan,
    )
    synthesized_materials = (
        _validate_synthesized_materials(payload, material_specs=material_specs)
        if material_synthesis_context is not None
        else []
    )
    candidate_content = _build_validated_candidate_content(
        case,
        blueprint=blueprint,
        variant_specs_by_attempt=[(None, variant_specs)],
        material_synthesis_context=material_synthesis_context,
        material_specs=material_specs,
        synthesized_materials=synthesized_materials,
    )

    rubric_prompt = _rubric_request_prompt(
        case,
        blueprint=blueprint,
        source_grounding_hint=source_grounding_hint,
        memory_context=memory_context,
        material_synthesis_context=material_synthesis_context,
        synthesized_materials=synthesized_materials,
    )
    rubric_context = LLMCallContext(
        **{
            **llm_context.as_log_dict(),
            "purpose": "generate_rubric_dimensions",
        }
    )
    rubric_output = provider.generate_rubric(rubric_prompt, context=rubric_context)
    rubric_payload = _parse_rubric_payload(rubric_output.content)
    rubric = _build_validated_rubric(
        rubric_payload,
        candidate_content=candidate_content,
    )

    rubric_model_trace = ModelInvocationTrace(
        provider=rubric_output.provider,
        model=rubric_output.model,
        latency_ms=rubric_output.latency_ms,
        gateway_call_id=getattr(rubric_output, "gateway_call_id", None),
        gateway_duration_ms=getattr(rubric_output, "gateway_duration_ms", None),
        gateway_attempted_retries=getattr(rubric_output, "gateway_attempted_retries", None),
        gateway_attempted_fallbacks=getattr(rubric_output, "gateway_attempted_fallbacks", None),
    )
    trace = ModelInvocationTrace(
        provider=output.provider,
        model=output.model,
        latency_ms=output.latency_ms,
        gateway_call_id=getattr(output, "gateway_call_id", None),
        gateway_duration_ms=getattr(output, "gateway_duration_ms", None),
        gateway_attempted_retries=getattr(output, "gateway_attempted_retries", None),
        gateway_attempted_fallbacks=getattr(output, "gateway_attempted_fallbacks", None),
    )
    return _build_generation_result(
        case,
        blueprint=blueprint,
        candidate_content=candidate_content,
        rubric=rubric,
        synthesized_materials=synthesized_materials,
        material_synthesis_passed=material_synthesis_context is not None,
        model_trace=trace,
        rubric_model_trace=rubric_model_trace,
    )
