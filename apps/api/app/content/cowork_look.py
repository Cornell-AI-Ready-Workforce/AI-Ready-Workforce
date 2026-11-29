"""Stored look values, including the sole retired named alias."""

from collections.abc import Mapping
from copy import deepcopy
from typing import Any

from pydantic import ValidationError

from app.core.config import read_legacy_document_accent
from app.schemas.document_look import DocumentLook, LookValidationError

# Stored families and snapshots keep these six L582 values; new authoring accepts only look.
_FROZEN_LEGACY_LOOK = {
    "light": {"doc-accent": "#c50f2d", "doc-accent-fill": "#c8102e", "doc-on-accent": "#ffffff"},
    "dark": {"doc-accent": "#f4878f", "doc-accent-fill": "#6b1d25", "doc-on-accent": "#f8e7e8"},
}


def legacy_accent_look(accent: Any) -> dict[str, Any]:
    configured = read_legacy_document_accent()
    if not configured or accent != configured:
        raise LookValidationError("look_value:document_accent")
    return deepcopy(_FROZEN_LEGACY_LOOK)


def snapshot_look(flow: Mapping[str, Any]) -> dict[str, Any] | None:
    if not isinstance(flow, Mapping):
        raise ValueError("look_value:flow_config")
    look = flow.get("look")
    accent = flow.get("document_accent")
    if accent is not None:
        if look is not None:
            raise ValueError("look_value:document_accent")
        look = legacy_accent_look(accent)
    if look is None:
        return None
    try:
        return DocumentLook.model_validate(look).model_dump(mode="json")
    except ValidationError as exc:
        raise ValueError(exc.errors()[0]["msg"].removeprefix("Value error, ")) from None
