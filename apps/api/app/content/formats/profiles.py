"""Profile helpers shared by formats with the same drawing contract."""

from collections.abc import Mapping
from typing import Any

from justhtml import Element, JustHTML

from app.content.formats.spec import FormatContentError, FormatProfile


def no_profile(content: Any, metadata: Mapping | None) -> None:
    return None


def spreadsheet_profile(content: Any, metadata: Mapping | None) -> FormatProfile:
    return "spreadsheet"


def html_profile(content: Any, allowed: tuple[FormatProfile | None, ...]) -> FormatProfile | None:
    if content is None:
        return None
    if not isinstance(content, str):
        raise FormatContentError("profile_unknown")
    document = JustHTML(content, sanitize=False, scripting_enabled=True, iframe_srcdoc=True).root
    root = next(child for child in document.children if isinstance(child, Element) and child.name == "html")
    profile = root.attrs.get("data-profile")
    if profile not in allowed or (profile is None and "data-profile" in root.attrs):
        raise FormatContentError("profile_unknown")
    return profile
