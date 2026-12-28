"""Generated attempt source packs."""

from __future__ import annotations

import re
from typing import Any
from uuid import UUID, uuid4

from app.models.jobs import JobRunModel
from app.schemas.source_packs import SourcePackMaterial
from app.schemas.task_families import TaskFamilyFlowConfig
from app.repositories.runtime import case_repository, source_pack_repository
from app.content.material_conversion import convert_material, converted_mode
from app.content.material_retirement import refuse_retired_material
from app.content.source_html_rules import STAMP_KEY
from app.core.source_html import static_source_stamp
from app.services.form_b_html import HTML_FORMATS, form_b_html


def html_material(material: SourcePackMaterial) -> SourcePackMaterial:
    """A generated Markdown material in its HTML format (H34); a converted source is stamped: it has no script."""
    if converted_mode(material.id, material.metadata) is None:
        refuse_retired_material(material.content, material.metadata, material.metadata.get("path") or material.title)
        return material
    content, metadata = convert_material(material.id, material.title, material.content, material.metadata)
    return material.model_copy(update={"content": content, "metadata": metadata})


_FORM_B_WORD_SWAPS = {
    "customer": "client",
    "manager": "team lead",
    "queue": "backlog",
    "refund": "service credit",
    "proposal": "submission",
    "foundation": "sponsor",
    "faculty": "principal investigator",
    "account": "portfolio",
}


def _form_b_digits(text: str) -> str:
    return text.translate(str.maketrans("0123456789", "3456789012"))


def _form_b_text(text: str) -> str:
    shifted = _form_b_digits(text)
    for source, replacement in _FORM_B_WORD_SWAPS.items():
        shifted = re.sub(
            rf"\b{source}\b",
            replacement,
            shifted,
            flags=re.IGNORECASE,
        )
    return shifted


def _generated_form_b_content(content: str, *, material_index: int, content_mode: object = None) -> str:
    """Change synthetic surface facts while preserving the evidence category.

    HTML formats change only reader text and stay valid (form_b_html.py)."""

    day = 10 + material_index
    # COPY? Provisional generated source-pack framing for the candidate.
    framing = (
        "Near-transfer Form B synthetic record. "
        f"Reference date: 2031-09-{day:02d}. "
        f"Stakeholder: Taylor Morgan, alternate cohort B-{material_index + 1}."
    )
    if content_mode in HTML_FORMATS:
        return form_b_html(content, str(content_mode), text=_form_b_text, digits=_form_b_digits, framing=framing)
    return f"{framing}\n\n{_form_b_text(content)}"


def _materialize_generated_attempt_flow(
    *,
    job: JobRunModel,
    generated: Any,
    baseline_pack: Any,
    material_formats: str,
) -> Any:
    """Bind a generated family to the attempt protocol declared at intake."""
    from app.services.jobs import _now

    raw_flow = job.request_payload.get("flow_config")
    if not isinstance(raw_flow, dict):
        return generated
    flow_config = TaskFamilyFlowConfig.model_validate(raw_flow)
    if len(generated.task_family.variants) < len(flow_config.attempts):
        raise ValueError("generated_flow_task_variants_missing")

    materialized_attempts = []
    source_pack_ids: list[str] = []
    authored_attempt_variant_ids = (
        generated.task_family.generation_diagnostics.get(
            "authored_attempt_variant_ids"
        )
        if job.request_payload.get("generation_mode") == "authored"
        else None
    )
    for index, attempt in enumerate(flow_config.attempts):
        if isinstance(authored_attempt_variant_ids, dict):
            raw_variant_ids = authored_attempt_variant_ids.get(attempt.key)
            if not isinstance(raw_variant_ids, list) or not raw_variant_ids:
                raise ValueError(
                    f"authored_attempt_variants_missing:{attempt.key}"
                )
            selected_variant_id = UUID(str(raw_variant_ids[0]))
            variant = next(
                (
                    candidate
                    for candidate in generated.task_family.variants
                    if candidate.id == selected_variant_id
                ),
                None,
            )
            if variant is None:
                raise ValueError(
                    f"authored_attempt_variant_not_found:{attempt.key}"
                )
        else:
            variant = generated.task_family.variants[index]
        if index == 0:
            attempt_pack = baseline_pack
        else:
            transfer_material = SourcePackMaterial(
                id=f"generated_transfer_brief_{index + 1}",
                title=f"Generated near-transfer brief: {attempt.pack_variant}",
                content=variant.prompt,
                metadata={
                    "candidate_visible": True,
                    "artifact_type": "md",
                    "flow_attempt_key": attempt.key,
                    "source_pack_variant": attempt.pack_variant,
                },
            )
            transfer_material = html_material(transfer_material)
            baseline_permissions = dict(baseline_pack.permissions or {})
            baseline_version = str(
                baseline_permissions.get("source_pack_version") or "generated"
            )
            sibling_materials = []
            for material_index, material in enumerate(baseline_pack.materials):
                content = material.content
                metadata = dict(material.metadata)
                if material.id != "ai_use_policy":
                    content = _generated_form_b_content(
                        content,
                        material_index=material_index,
                        content_mode=metadata.get("content_mode"),
                    )
                    # The changed source needs a new pack build check; without a script the static
                    # checks are the whole check, so it is stamped here.
                    metadata.pop(STAMP_KEY, None)
                    if metadata.get("content_mode") == "source_html_v1" and (stamp := static_source_stamp(content)):
                        metadata[STAMP_KEY] = stamp
                sibling_materials.append(
                    material.model_copy(
                        deep=True,
                        update={
                            "content": content,
                            "metadata": {
                                **metadata,
                                "flow_attempt_key": attempt.key,
                                "source_pack_variant": attempt.pack_variant,
                                "near_transfer_form": True,
                            },
                        },
                    )
                )
            attempt_pack = baseline_pack.model_copy(
                update={
                    "id": uuid4(),
                    "title": (
                        f"{baseline_pack.title} — {attempt.pack_variant} "
                        "near-transfer form"
                    ),
                    "materials": sibling_materials + [transfer_material],
                    "permissions": {
                        **baseline_permissions,
                        "source_pack_version": (
                            f"{baseline_version}:{attempt.pack_variant}"
                        ),
                        "source_pack_variant": attempt.pack_variant,
                        "source_pack_variant_of": str(baseline_pack.id),
                        "flow_attempt_key": attempt.key,
                    },
                    "status": "draft",
                    "review_note": (
                        "Generated near-transfer form awaiting named-human "
                        "curation and approval."
                    ),
                    "approved_by": None,
                    "approved_at": None,
                    "created_at": _now(),
                    "updated_at": _now(),
                }
            )
            source_pack_repository.save_pack(attempt_pack)

        if attempt.rubric_behavior == "baseline":
            rubric_id = generated.rubric.id
        elif attempt.rubric_id is None:
            raise ValueError(
                f"generated_flow_swapped_rubric_required:{attempt.key}"
            )
        else:
            rubric_id = attempt.rubric_id
            if case_repository.get_rubric(rubric_id) is None:
                raise ValueError(
                    f"generated_flow_swapped_rubric_not_found:{attempt.key}"
                )

        source_pack_ids.append(str(attempt_pack.id))
        materialized_attempts.append(
            attempt.model_copy(
                update={
                    "task_variant_id": variant.id,
                    "source_pack_id": attempt_pack.id,
                    "rubric_id": rubric_id,
                }
            )
        )

    materialized_flow = flow_config.model_copy(
        update={"attempts": materialized_attempts}
    )
    diagnostics = {
        **generated.task_family.generation_diagnostics,
        "source_pack_ids": source_pack_ids,
        "generated_attempt_count": len(materialized_attempts),
    }
    generated.task_family = generated.task_family.model_copy(
        update={
            "flow_config": materialized_flow,
            "generation_diagnostics": diagnostics,
        }
    )
    return generated
