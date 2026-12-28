from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Sequence, TypedDict

from app.schemas.task_families import GenerationResult
from app.schemas.cases import (
    CaseSpec,
    Rubric,
    RubricDimension,
    TaskVariant,
)
from app.schemas.task_families import (
    TaskFamily,
)
from app.services.fluency_framework import FRAMEWORK_SCORED_KEYS
from app.services.platform_templates import EXPECTED_EVENTS, ASSESSMENT_EXPECTED_EVENTS
from app.services.case_blueprints import compile_case_blueprint

MIN_VARIANT_JACCARD_DISTANCE = 0.18
DEFAULT_VARIANT_COUNT = 12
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


def _synthesis_words(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", value.lower())


def _grounding_terms(values: Iterable[str]) -> set[str]:
    return {
        word
        for value in values
        for word in _synthesis_words(value)
        if len(word) >= 4 and word not in GROUNDING_STOPWORDS
    }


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
) -> int:
    if variant_count is None:
        return DEFAULT_VARIANT_COUNT
    if variant_count < 1 or variant_count > MAX_VARIANT_COUNT:
        raise ValueError(f"variant_count_out_of_range:{variant_count}")
    return variant_count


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
    """Validate the inline authored variants and rubric."""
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
    shared_grounding_text = [
        case.title,
        case.scenario,
        _source_grounding_hint(case),
        *blueprint.artifact_refs,
        ", ".join(blueprint.artifact_refs),
    ]
    allowed_identifier_text = [
        case.title,
        *(
            artifact_ref
            for artifact_ref in blueprint.artifact_refs
            if not any(character.isspace() for character in artifact_ref)
        ),
    ]
    allowed_identifier_tokens = {
        token
        for value in allowed_identifier_text
        for token in _synthesis_words(value)
    } | SHARED_GROUNDING_CONNECTIVES
    _assert_no_candidate_prompt_leakage(variant_prompts)
    _assert_no_candidate_prompt_scaffolding(variant_prompts)
    return _ValidatedCandidateContent(
        variants=variants,
        variant_prompts=variant_prompts,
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
        candidate_content.variant_prompts,
        rubric,
        allowed_shared_text=candidate_content.shared_grounding_text,
        allowed_identifier_tokens=(
            candidate_content.allowed_identifier_tokens
        ),
    )
    return rubric


def _build_generation_result(
    case: CaseSpec,
    *,
    blueprint: Any,
    candidate_content: _ValidatedCandidateContent,
    rubric: Rubric,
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
    }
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
        resolved_variant_count = _resolve_variant_count(variant_count)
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
        )
    except AuthoredContentValidationError:
        raise
    except (RuntimeError, ValueError) as exc:
        raise AuthoredContentValidationError(str(exc)) from exc
