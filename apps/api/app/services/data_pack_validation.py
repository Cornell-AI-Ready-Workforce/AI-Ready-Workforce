"""Versioned validation for task-family data-pack attempt protocols."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from uuid import UUID

from app.repositories.family_content import FamilyContent
from app.schemas.cases import Rubric, TaskVariant
from app.schemas.source_packs import SourcePack
from app.schemas.task_families import TaskFamily
from app.schemas.task_families import TaskFamilyAttemptConfig
from app.repositories.runtime import (
    case_repository,
    source_pack_repository,
)
from app.services.case_blueprints import compile_case_blueprint
from app.content.deck_html_rules import DeckHTMLValidationError
from app.content.material_retirement import refuse_retired_materials
from app.content.output_html_rules import OutputHTMLValidationError
from app.content.source_html_rules import SourceHTMLValidationError
from app.core.deck_html import canonicalize_deck
from app.core.output_html import canonicalize_output
from app.content.output_slots import OutputDeliverableError, slot_profiles
from app.core.source_html import check_source_stamp, validate_source_html
from app.services.source_packs import generated_placeholder_material_titles
from app.repositories.store import store
from app.services.scoring_unit_checks import require_live_scoring


DATA_PACK_CONTRACT_VERSION = "1.0"
VARIANT_FILENAME_EXTENSIONS = (
    "csv|md|json|html|pdf|txt|xlsx|xls|docx|png|jpg|jpeg|yaml|yml|pptx|"
    "tsv|log|xml|zip|sql"
)
VARIANT_FILENAME_PATTERN = re.compile(
    rf"[A-Za-z0-9_.-]+\.(?:{VARIANT_FILENAME_EXTENSIONS})\b",
    re.IGNORECASE,
)


class DataPackValidationError(ValueError):
    """The task family cannot be published or snapshotted as an instrument."""


def _check_html_material(attempt_key: str, material, mode: str) -> None:
    """An output material is stored canonical, like a deck. A source passes the static
    checks and carries the pack build stamp of its content (source_unchecked); it is never a draft."""
    kind = "output" if mode == "output_html_v1" else "source"
    prefix = f"source_pack_material_{kind}_invalid:{attempt_key}:{material.id}"
    if material.metadata.get("artifact_type") != "html":
        raise DataPackValidationError(f"{prefix}:{kind}_artifact_type")
    if kind == "source" and material.metadata.get("ai_draft"):
        raise DataPackValidationError(f"{prefix}:source_ai_draft")
    try:
        if kind == "output" and material.content != canonicalize_output(material.content).decode("utf-8"):
            raise DataPackValidationError(f"{prefix}:not_canonical")
        if kind == "source":
            validate_source_html(material.content)
            check_source_stamp(material.content, material.metadata)
    except (OutputHTMLValidationError, SourceHTMLValidationError) as exc:
        raise DataPackValidationError(f"{prefix}:{exc.rule}") from exc


@dataclass(frozen=True)
class ResolvedAttemptInstrument:
    index: int
    config: TaskFamilyAttemptConfig
    variant: TaskVariant
    source_pack: SourcePack | None
    rubric: Rubric


def _variant_for_attempt(
    task_family: TaskFamily,
    attempt: TaskFamilyAttemptConfig,
    *,
    index: int,
) -> TaskVariant:
    if attempt.task_variant_id is not None:
        variant = next(
            (
                candidate
                for candidate in task_family.variants
                if candidate.id == attempt.task_variant_id
            ),
            None,
        )
        if variant is None:
            raise DataPackValidationError(
                f"flow_config_task_variant_not_found:{attempt.key}"
            )
        return variant
    if not task_family.variants:
        raise DataPackValidationError(
            f"flow_config_task_variant_not_found:{attempt.key}"
        )
    # Single-attempt families historically offered a variant pool. Selection is
    # pinned when the session is created; the protocol's first variant remains
    # the deterministic default when no explicit id is declared.
    if index == 1:
        return task_family.variants[0]
    if len(task_family.variants) >= index:
        return task_family.variants[index - 1]
    raise DataPackValidationError(
        f"flow_config_task_variant_not_found:{attempt.key}"
    )


def _pack_for_attempt(
    task_family: TaskFamily,
    attempt: TaskFamilyAttemptConfig,
    *,
    tenant_id: str,
    index: int,
    content: FamilyContent | None = None,
) -> SourcePack | None:
    case = content.case if content is not None else case_repository.get_case(task_family.case_id)
    if case is None or case.tenant_id != tenant_id:
        raise DataPackValidationError("task_family_case_not_found_for_tenant")
    pack_id = attempt.source_pack_id
    if pack_id is None and index == 1:
        pack_id = case.source_pack_id
    if pack_id is None:
        if task_family.flow_config.attempt_mode == "two_attempt":
            raise DataPackValidationError(
                f"flow_config_required_source_pack_not_found:{attempt.key}"
            )
        return None
    pack = content.packs.get(pack_id) if content is not None else source_pack_repository.get_pack(pack_id)
    if pack is None or pack.tenant_id != tenant_id:
        raise DataPackValidationError(
            f"flow_config_required_source_pack_not_found:{attempt.key}"
        )
    declared_variant = pack.permissions.get("source_pack_variant")
    if task_family.flow_config.attempt_mode == "two_attempt" and (
        not isinstance(declared_variant, str) or not declared_variant.strip()
    ):
        raise DataPackValidationError(
            f"flow_config_source_pack_variant_missing:{attempt.key}"
        )
    if isinstance(declared_variant, str) and declared_variant.strip() != attempt.pack_variant:
        raise DataPackValidationError(
            f"flow_config_source_pack_variant_mismatch:{attempt.key}"
        )
    placeholders = generated_placeholder_material_titles(pack)
    if placeholders:
        raise DataPackValidationError(
            f"source_pack_placeholders_present:{attempt.key}:"
            + ",".join(placeholders)
        )
    for material in pack.materials:
        if material.metadata.get("content_mode") in ("output_html_v1", "source_html_v1"):
            _check_html_material(attempt.key, material, material.metadata["content_mode"])
        if material.metadata.get("content_mode") == "deck_html_v1":
            if material.metadata.get("artifact_type") != "html":
                raise DataPackValidationError(
                    f"source_pack_material_deck_invalid:{attempt.key}:{material.id}:deck_artifact_type"
                )
            try:
                canonical = canonicalize_deck(material.content).decode("utf-8")
                if material.content != canonical:
                    raise DataPackValidationError(
                        f"source_pack_material_deck_invalid:{attempt.key}:{material.id}:not_canonical"
                    )
            except DeckHTMLValidationError as exc:
                raise DataPackValidationError(
                    f"source_pack_material_deck_invalid:{attempt.key}:{material.id}:{exc.rule}"
                ) from exc
        deliverable = material.metadata.get("deliverable")
        if (
            material.metadata.get("candidate_visible") is True
            and isinstance(deliverable, str)
            and deliverable.strip()
        ):
            if not material.metadata.get("ai_draft"):
                raise DataPackValidationError(
                    "source_pack_deliverable_ai_draft_required:"
                    f"{attempt.key}:{material.id}"
                )
            deliverable_label = material.metadata.get("deliverable_label")
            if (
                not isinstance(deliverable_label, str)
                or not deliverable_label.strip()
            ):
                raise DataPackValidationError(
                    "source_pack_deliverable_label_required:"
                    f"{attempt.key}:{material.id}"
                )
    return pack


def _rubric_for_attempt(
    task_family: TaskFamily,
    attempt: TaskFamilyAttemptConfig,
    *,
    tenant_id: str,
    content: FamilyContent | None = None,
) -> Rubric:
    rubric_id = attempt.rubric_id or task_family.rubric_id
    if attempt.rubric_behavior == "swapped" and attempt.rubric_id is None:
        raise DataPackValidationError(
            f"flow_config_swapped_rubric_required:{attempt.key}"
        )
    rubric_payload = (content.rubrics if content is not None else store.rubrics).get(UUID(str(rubric_id)))
    owner_tenant_id = (
        rubric_payload.get("owner_tenant_id")
        if isinstance(rubric_payload, dict)
        else None
    )
    if rubric_payload is None or owner_tenant_id not in {None, tenant_id}:
        raise DataPackValidationError(
            f"flow_config_rubric_not_found_for_tenant:{attempt.key}"
        )
    rubric = Rubric.model_validate(rubric_payload)
    if not rubric.dimensions:
        raise DataPackValidationError(
            f"flow_config_rubric_dimensions_required:{attempt.key}"
        )
    for dimension in rubric.dimensions:
        if dimension.weight <= 0 or not dimension.score_bands:
            raise DataPackValidationError(
                f"flow_config_rubric_dimension_invalid:{attempt.key}:{dimension.key}"
            )
    return rubric


def resolve_data_pack_attempts(
    task_family: TaskFamily,
    *,
    tenant_id: str,
    content: FamilyContent | None = None,
) -> list[ResolvedAttemptInstrument]:
    if task_family.data_pack_contract_version != DATA_PACK_CONTRACT_VERSION:
        raise DataPackValidationError(
            "unsupported_data_pack_contract_version:"
            f"{task_family.data_pack_contract_version}"
        )

    resolved: list[ResolvedAttemptInstrument] = []
    for index, attempt in enumerate(task_family.flow_config.attempts, start=1):
        resolved.append(
            ResolvedAttemptInstrument(
                index=index,
                config=attempt,
                variant=_variant_for_attempt(task_family, attempt, index=index),
                source_pack=_pack_for_attempt(
                    task_family,
                    attempt,
                    tenant_id=tenant_id,
                    index=index,
                    content=content,
                ),
                rubric=_rubric_for_attempt(
                    task_family,
                    attempt,
                    tenant_id=tenant_id,
                    content=content,
                ),
            )
        )
    return resolved


def _validate_variant_material_references(
    task_family: TaskFamily,
    resolved: list[ResolvedAttemptInstrument],
    content: FamilyContent | None = None,
) -> None:
    case = content.case if content is not None else case_repository.get_case(task_family.case_id)
    if case is None:
        raise DataPackValidationError("task_family_case_not_found_for_tenant")
    dataset_filenames = {
        Path(dataset.name).name.lower()
        for dataset in compile_case_blueprint(case).datasets
        if dataset.name.strip()
    }

    authored_variant_ids = task_family.generation_diagnostics.get(
        "authored_attempt_variant_ids"
    )
    if authored_variant_ids is not None and not isinstance(
        authored_variant_ids, dict
    ):
        raise DataPackValidationError(
            "authored_attempt_variant_ids_invalid:mapping_required"
        )
    if isinstance(authored_variant_ids, dict):
        expected_attempt_keys = {
            attempt.config.key for attempt in resolved
        }
        if set(authored_variant_ids) != expected_attempt_keys:
            raise DataPackValidationError(
                "authored_attempt_variant_ids_invalid:attempts_mismatch"
            )

    variants_by_id = {str(variant.id): variant for variant in task_family.variants}
    for attempt in resolved:
        variants = task_family.variants
        if isinstance(authored_variant_ids, dict):
            raw_variant_ids = authored_variant_ids.get(attempt.config.key)
            if (
                not isinstance(raw_variant_ids, list)
                or not raw_variant_ids
                or any(
                    not isinstance(variant_id, str) or not variant_id.strip()
                    for variant_id in raw_variant_ids
                )
                or len(set(raw_variant_ids)) != len(raw_variant_ids)
            ):
                raise DataPackValidationError(
                    "authored_attempt_variant_ids_invalid:"
                    f"{attempt.config.key}"
                )
            missing_variant_ids = [
                variant_id
                for variant_id in raw_variant_ids
                if variant_id not in variants_by_id
            ]
            if missing_variant_ids:
                raise DataPackValidationError(
                    "authored_attempt_variant_not_found:"
                    f"{attempt.config.key}:{missing_variant_ids[0]}"
                )
            variants = [variants_by_id[variant_id] for variant_id in raw_variant_ids]

        source_pack = attempt.source_pack
        allowed_filenames = set(dataset_filenames)
        if source_pack is not None:
            for material in source_pack.materials:
                if material.metadata.get("candidate_visible") is not True:
                    continue
                basename = Path(material.title).name
                allowed_filenames.add(basename.lower())
                deliverable = material.metadata.get("deliverable")
                extension = Path(basename).suffix.lstrip(".")
                if (
                    isinstance(deliverable, str)
                    and deliverable.strip()
                    and extension
                ):
                    allowed_filenames.add(
                        f"{deliverable.strip()}.{extension}".lower()
                    )
        material_deliverable_ids: set[str] = set()
        if source_pack is not None:
            material_deliverable_ids = {
                deliverable.strip()
                for material in source_pack.materials
                if isinstance(
                    deliverable := material.metadata.get("deliverable"),
                    str,
                )
                and deliverable.strip()
            }

        for variant in variants:
            referenced_filenames: list[tuple[str, tuple[int, int] | None]] = [
                (match.group(0), match.span())
                for match in VARIANT_FILENAME_PATTERN.finditer(
                    variant.prompt
                )
            ]
            referenced_filenames.extend(
                (Path(reference.strip()).name, None)
                for reference in variant.artifact_refs
                if isinstance(reference, str)
            )
            for filename, span in referenced_filenames:
                if filename.lower() not in allowed_filenames:
                    span_detail = (
                        f":{span[0]}-{span[1]}"
                        if span is not None
                        else ""
                    )
                    raise DataPackValidationError(
                        "variant_prompt_material_not_found:"
                        f"{attempt.config.key}:{variant.id}:{filename}"
                        f"{span_detail}"
                    )

            checked_deliverable_ids = material_deliverable_ids | {
                deliverable.strip()
                for deliverable in variant.deliverables
                if deliverable.strip()
            }
            for deliverable_id in sorted(
                identifier
                for identifier in checked_deliverable_ids
                if "_" in identifier
            ):
                bare_id_pattern = re.compile(
                    rf"(?<![A-Za-z0-9_-]){re.escape(deliverable_id)}"
                    rf"(?![A-Za-z0-9_-])"
                    rf"(?!\.(?:{VARIANT_FILENAME_EXTENSIONS})\b)",
                    re.IGNORECASE,
                )
                match = bare_id_pattern.search(variant.prompt)
                if match is not None:
                    start, end = match.span()
                    raise DataPackValidationError(
                        "variant_prompt_bare_deliverable_id:"
                        f"{attempt.config.key}:{variant.id}:"
                        f"{deliverable_id}:{start}-{end}"
                    )


def validate_data_pack(
    task_family: TaskFamily,
    *,
    tenant_id: str,
    content: FamilyContent | None = None,
    catalog_quotes: bool = False,
) -> list[ResolvedAttemptInstrument]:
    """`catalog_quotes` adds the price catalog check: publication, activation and the validate endpoint."""
    from app.services.deliverable_roles import check_deliverable_roles
    from app.services.feedback_labels import check_task_feedback_labels

    config = task_family.flow_config
    # First, so a retired protocol reports its own code before the label check.
    if catalog_quotes and config.scoring_protocol != "steps_v1":
        raise DataPackValidationError(f"scoring_protocol_retired:{config.scoring_protocol}")
    resolved = resolve_data_pack_attempts(task_family, tenant_id=tenant_id, content=content)
    materials = {attempt.config.key: attempt.source_pack.materials if attempt.source_pack else [] for attempt in resolved}
    try:
        # A saved draft may predate admission checks. Prospective bundles and activations
        # already check their materials on input, where stored reverts are distinguishable.
        if catalog_quotes and content is None and task_family.status != "published":
            for key, group in materials.items():
                refuse_retired_materials(group, f"materials/{key}")
        # Before the unit check, whose refusal names no authored slot (L535).
        check_deliverable_roles(config.deliverable_roles, materials)
        if config.assistant_persona == "generic_v3":
            check_task_feedback_labels(config.model_dump(mode="json"), materials)
    except ValueError as exc:
        raise DataPackValidationError(str(exc)) from exc
    if catalog_quotes:
        # The unit check reads the materials of each attempt.
        require_live_scoring(config, task_family.scoring_unit, materials)
        # The steps_v1 cards read the label of each mapped deliverable after the judge calls, with or without a unit.
        if config.deliverable_roles:
            try:
                check_task_feedback_labels(config.model_dump(mode="json"), materials)
            except ValueError as exc:
                raise DataPackValidationError(str(exc)) from exc
    for attempt in resolved if catalog_quotes else ():
        from app.services.session_evidence import catalog_quote_miss

        try:
            service = catalog_quote_miss(attempt.source_pack.materials if attempt.source_pack else [])
        except ValueError as exc:
            raise DataPackValidationError(f"{exc}:{attempt.config.key}") from exc
        if service:
            raise DataPackValidationError(f"price_catalog_source_quote_invalid:{attempt.config.key}:{service}")
    _validate_variant_material_references(task_family, resolved, content=content)
    # Output slots come from the output materials; one slot holds one profile.
    for attempt in resolved:
        try:
            slot_profiles(attempt.source_pack.materials if attempt.source_pack else [])
        except OutputDeliverableError as exc:
            raise DataPackValidationError(f"{exc}:{attempt.config.key}") from exc
    if task_family.flow_config.attempt_mode == "two_attempt":
        material_sets = [
            attempt.source_pack.materials
            for attempt in resolved
            if attempt.source_pack is not None
        ]
        if len(material_sets) != 2:
            raise DataPackValidationError(
                "two_attempt_flow_requires_two_source_packs"
            )
        if material_sets[0] == material_sets[1]:
            raise DataPackValidationError(
                "two_attempt_flow_requires_distinct_source_packs"
            )
    return resolved


def attempt_by_key(
    task_family: TaskFamily,
    *,
    tenant_id: str,
    attempt_key: str | None,
    attempt_index: int | None = None,
    content: FamilyContent | None = None,
) -> ResolvedAttemptInstrument:
    resolved = validate_data_pack(task_family, tenant_id=tenant_id, content=content)
    if attempt_key is not None:
        selected = next(
            (
                attempt
                for attempt in resolved
                if attempt.config.key == attempt_key
            ),
            None,
        )
        if selected is None:
            raise DataPackValidationError(
                f"flow_config_attempt_not_found:{attempt_key}"
            )
        return selected
    if attempt_index is not None:
        if attempt_index < 1 or attempt_index > len(resolved):
            raise DataPackValidationError(
                f"flow_config_attempt_index_invalid:{attempt_index}"
            )
        return resolved[attempt_index - 1]
    return resolved[0]
