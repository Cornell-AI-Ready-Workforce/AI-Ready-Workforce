"""Reject retired material formats at authoring boundaries, without changing stored readers."""

import json
from collections.abc import Iterable
from typing import Any

from app.schemas.documents import is_document_v1


def refuse_retired_material(content: str, metadata: dict[str, Any], label: object) -> None:
    retired = metadata.get("content_mode") == "document_v1"
    if not retired:
        try:
            retired = is_document_v1(json.loads(content))
        except (ValueError, TypeError):
            pass
    if retired:
        raise ValueError(f"format_retired:{label}: use convert_material to convert document_v1 to HTML")


def refuse_retired_materials(materials: Iterable[Any], folder: str) -> None:
    for material in materials:
        path = material.metadata.get("path") or material.title
        refuse_retired_material(material.content, material.metadata, f"{folder}/{path}")
