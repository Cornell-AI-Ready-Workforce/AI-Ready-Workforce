"""Output slots of a pack or a frozen instrument: each candidate-visible output_html_v1 material's
slot and profile (architecture/output-html-v1.md § Identity). Pure: no session or store reads."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from lxml import etree, html

from app.content.output_html_rules import PROFILES

class OutputDeliverableError(ValueError):
    pass


def material_profile(content: Any, material_id: str) -> str:
    """The data-profile of a validated output material, read from its root element."""
    try:
        profile = html.document_fromstring(content).get("data-profile")
    except (etree.ParserError, ValueError, TypeError):
        profile = None
    if profile not in PROFILES:
        raise OutputDeliverableError(f"output_deliverable_profile_invalid:{material_id}")
    return profile


def _output_materials(materials: Iterable[Any]) -> list[tuple[str, str, str, str]]:
    """(slot, path, content, material id) of each candidate-visible output_html_v1 material."""
    rows = []
    for material in materials:
        item = material if isinstance(material, Mapping) else material.model_dump()
        metadata = item.get("metadata") or {}
        if (metadata.get("candidate_visible") is True and metadata.get("content_mode") == "output_html_v1"
                and isinstance(metadata.get("deliverable"), str) and metadata["deliverable"].strip()):
            rows.append((metadata["deliverable"], str(metadata.get("path") or ""), item.get("content"),
                         str(item.get("id"))))
    return rows


def slot_profiles(materials: Iterable[Any]) -> dict[str, str]:
    """Slot key to profile, from the slot's output materials; one slot never holds two profiles."""
    profiles: dict[str, str] = {}
    for slot, _, content, material_id in _output_materials(materials):
        profile = material_profile(content, material_id)
        if profiles.setdefault(slot, profile) != profile:
            raise OutputDeliverableError(f"output_deliverable_profile_conflict:{slot}")
    return profiles


def output_deliverable_profiles(snapshot: dict[str, Any]) -> dict[str, str]:
    """The output slots of a frozen instrument; empty without output deliverables."""
    return slot_profiles(snapshot.get("pack", {}).get("materials", []))


def output_deliverable_path_profiles(snapshot: dict[str, Any]) -> dict[str, str]:
    """The path of each candidate-visible output material, with its profile."""
    return {path: material_profile(content, material_id)
            for _, path, content, material_id in _output_materials(snapshot.get("pack", {}).get("materials", []))}
