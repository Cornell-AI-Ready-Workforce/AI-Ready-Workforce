"""The scoring unit of a test family's own materials (test data only).

A test family that publishes, activates, is imported, pushed or assigned, or launches carries a scoring unit, as
production families do. family_unit builds one that check_scoring_unit passes for the family's materials: the
draft 13 package rubric and the study1 binding bytes under the scenario id test_family. Task N reads the study1
task N facts sheet, with each source retitled to a candidate-visible source of attempt N, so the binding, facts
and rubric pins are its own. The label is test_<hash>_v1 of the unit files: two families with the same sources
share one label, and a bundle import refuses a label that the library stores with other unit bytes.

unit_flow_config names the unit binding and gives the deliverable roles and labels and the primary source label
that the unit checks need. attach_unit writes a unit and its binding onto a stored family: only a bundle import
stores a unit, so no API gives a case-generated, intake-drafted, minted or directly stored family one.
"""

import hashlib
import json
from collections.abc import Mapping, Sequence
from functools import cache
from importlib.resources import files
from typing import Any
from uuid import UUID

from steps_unit import reference

ENGINE_RUBRIC = "src/aiw_research/schemas/rubrics/study1-draft13.json"
BINDING = "scenario/binding.json"
OVERLAY = "schemas/steps_v6/study1-facts-fields.json"
# The packet row label of a binding without primary_source_label (aiw_scoring.packets.SOURCE_LABEL), in lower case.
SOURCE_LABEL = "request email"


def _text(path: str) -> str:
    # read_bytes keeps every byte; read_text would translate newlines.
    return files("aiw_scoring").joinpath(path).read_bytes().decode("utf-8")


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _field(row: Any, key: str) -> Any:
    return row.get(key) if isinstance(row, Mapping) else getattr(row, key)


def source_titles(materials: Sequence[Any]) -> tuple[str, ...]:
    """Collect visible source titles so the facts match what ``check_binding`` validates."""
    titles = []
    for row in materials:
        metadata = _field(row, "metadata") or {}
        if metadata.get("candidate_visible") is not True or metadata.get("ai_draft"):
            continue
        names = [metadata.get("path"), metadata.get("artifact_name"), _field(row, "title")]
        title = next(name.strip() for name in names if isinstance(name, str) and name.strip())
        titles.append(title.removeprefix("sources/"))
    return tuple(titles)


@cache
def _unit(titles: tuple[tuple[str, ...], ...], source_label: str) -> str:
    binding = json.loads(_text("schemas/rubrics/study1-binding.json"))
    overlay = json.loads(_text(OVERLAY))
    unit_files = {}
    rows = []
    for row, task_titles in zip(binding["facts"], titles, strict=False):
        task = row["task"]
        sheet = json.loads(_text(f"rating/facts-sheet-v1-task{task}.json"))
        for index, source in enumerate(sheet["sources"]):
            if task_titles:
                source["title"] = task_titles[index % len(task_titles)]
        text = json.dumps(sheet)
        path = f"scenario/facts-task{task}.json"
        unit_files[path] = text
        effective = {**overlay[str(task)], **sheet}
        rows.append({**row, "approved": {"file": path, "block": "document", "sha256": _sha(text)},
                     "effective_sha256": hashlib.sha256(json.dumps(effective, sort_keys=True).encode()).hexdigest()})
    binding.update(scenario_id="test_family", facts=rows)
    if source_label.casefold() != SOURCE_LABEL:
        # The binding schema needs a capital first letter; the unit checks compare labels in any case.
        binding["primary_source_label"] = source_label[:1].upper() + source_label[1:]
    unit_files[BINDING] = json.dumps(binding)
    label = "test_" + _sha(json.dumps(unit_files, sort_keys=True))[:12] + "_v1"
    return json.dumps({"version_label": label, "rubric": ENGINE_RUBRIC, "binding": BINDING, "files": unit_files})


def family_unit(materials: Sequence[Sequence[Any]], *, source_label: str | None = None) -> dict[str, Any]:
    """The unit of a family whose attempt N (from 1) holds materials[N - 1]; rows are dicts or SourcePackMaterial."""
    # Sorted, so a family whose packs list the same sources in another order has the same unit.
    titles = tuple(tuple(sorted(source_titles(rows))) for rows in materials)
    return json.loads(_unit(titles, source_label or SOURCE_LABEL))


def slot_materials() -> list[dict[str, Any]]:
    """Two AI-draft deliverable templates: the unit checks need a primary and an email slot in each attempt."""
    return [{"id": slot, "title": f"templates/{slot}.md", "content": f"# {label}\n",
             "metadata": {"candidate_visible": True, "path": f"templates/{slot}.md", "artifact_type": "md",
                          "deliverable": slot, "deliverable_label": label, "ai_draft": True}}
            for slot, label in (("memo", "Memo"), ("email", "Email"))]


def brief_material() -> dict[str, Any]:
    """A candidate-visible source: each facts sheet source must name a visible source of its attempt."""
    return {"id": "brief", "title": "sources/brief.md", "content": "# Brief\n",
            "metadata": {"candidate_visible": True, "path": "sources/brief.md", "artifact_type": "md",
                         "deliverable": None}}


def _slot(row: Any) -> str | None:
    metadata = _field(row, "metadata") or {}
    slot = metadata.get("deliverable")
    return slot if metadata.get("candidate_visible") is True and isinstance(slot, str) and slot.strip() else None


def _roles(materials: Sequence[Any]) -> tuple[dict[str, str], dict[str, str]]:
    """Primary and email roles for the first two deliverable slots of an attempt, and a lower-case label for each."""
    slots: dict[str, str] = {}
    for row in materials:
        if slot := _slot(row):
            label = str((_field(row, "metadata") or {}).get("deliverable_label") or slot.replace("_", " "))
            slots.setdefault(slot, label[:1].lower() + label[1:])
    # A slot named email takes the email role.
    roles = dict(zip(sorted(slots, key=lambda slot: slot == "email"), ("primary", "email"), strict=False))
    return roles, {slot: slots[slot] for slot in roles}


def unit_flow_config(flow_config: Mapping[str, Any], unit: Mapping[str, Any],
                     materials: Sequence[Sequence[Any]] = ()) -> dict[str, Any]:
    """flow_config on steps_v1, bound to the unit; roles, labels and the source label it lacks come from materials."""
    flow = {**flow_config, "scoring_protocol": "steps_v1", "scoring_binding": reference(unit)}
    if not flow.get("deliverable_roles") and materials:
        roles, labels = _roles(materials[0])
        if len(roles) == 2:
            flow.update(deliverable_roles=roles, deliverable_labels={**labels, **(flow.get("deliverable_labels") or {})})
    flow.setdefault("primary_source_label", SOURCE_LABEL)
    return flow


def bind_flow_config(flow_config: Mapping[str, Any], materials: Sequence[Sequence[Any]]) -> tuple[dict, dict]:
    """The unit of these materials and flow_config bound to it, for a manifest, a bundle or a request."""
    unit = family_unit(materials, source_label=flow_config.get("primary_source_label"))
    return unit_flow_config(flow_config, unit, materials), unit


def attach_unit(task_family_id: UUID | str, unit: Mapping[str, Any] | None = None, *,
                roles: bool = True) -> dict[str, Any]:
    """Store a unit on a stored family and bind its flow config to it; return the unit.

    Without unit, it is the unit of the family's own materials. With roles, the family also meets the publication
    checks: an attempt pack with fewer than two deliverable slots first gains slot_materials templates, a pack with
    no visible source gains brief_material, and the flow config gains the roles and labels that it lacks. A family
    that is stored published and only launched needs no roles. A given unit, such as an example folder's own,
    changes only the binding reference.
    """
    from app.repositories.runtime import case_repository, source_pack_repository
    from app.schemas.scoring_units import ScoringUnit
    from app.schemas.source_packs import SourcePackMaterial
    from app.schemas.task_families import TaskFamilyFlowConfig

    family = case_repository.get_task_family(UUID(str(task_family_id)))
    flow = family.flow_config.model_dump(mode="json")
    if unit is None:
        case = case_repository.get_case(family.case_id)
        packs = []
        for index, attempt in enumerate(family.flow_config.attempts):
            pack_id = attempt.source_pack_id or (case.source_pack_id if index == 0 else None)
            pack = source_pack_repository.get_pack(pack_id) if pack_id is not None else None
            if pack is None:
                packs.append([])
                continue
            slots = {_slot(row) for row in pack.materials} - {None}
            # The email template first, so a pack with one slot gains the email slot.
            added = [row for row in sorted(slot_materials(), key=lambda row: row["id"] != "email")
                     if row["id"] not in slots][:max(0, 2 - len(slots))]
            if not source_titles(pack.materials):
                added.append(brief_material())
            if roles and added:
                pack = pack.model_copy(update={"materials": [
                    *pack.materials, *(SourcePackMaterial.model_validate(row) for row in added)]})
                source_pack_repository.save_pack(pack)
            packs.append(pack.materials)
        unit = family_unit(packs, source_label=flow.get("primary_source_label"))
        if roles:
            flow = unit_flow_config(flow, unit, packs)
    flow.update(scoring_protocol="steps_v1", scoring_binding=reference(unit))
    case_repository.save_task_family(family.model_copy(update={
        "flow_config": TaskFamilyFlowConfig.model_validate(flow), "scoring_unit": ScoringUnit.model_validate(unit)}))
    return dict(unit)


def store_missing_unit(task_family_id: UUID | str, unit: Mapping[str, Any] | None = None) -> None:
    """attach_unit for a stored family that has no unit yet; a family that has one keeps it."""
    from app.repositories.runtime import case_repository

    family = case_repository.get_task_family(UUID(str(task_family_id)))
    if family is not None and family.scoring_unit is None:
        attach_unit(task_family_id, unit)
