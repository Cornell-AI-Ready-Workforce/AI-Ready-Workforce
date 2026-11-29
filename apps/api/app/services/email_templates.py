from __future__ import annotations

from dataclasses import dataclass
from html import escape
from pathlib import Path
import re
from types import MappingProxyType
from typing import Mapping


_TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates" / "email"
_PLACEHOLDER_RE = re.compile(r"{{([a-z][a-z0-9_]*)}}")
_TEMPLATE_VARIABLES = MappingProxyType(
    {
        "assessment_invite": frozenset(
            {
                "participant_label",
                "launch_url",
                "expiry",
                "org_name",
                "product_name",
            }
        ),
        "org_invite": frozenset(
            {
                "staff_label",
                "accept_url",
                "expiry",
                "org_name",
                "product_name",
            }
        ),
    }
)

class EmailTemplateError(ValueError):
    """Raised when a repository email template cannot be rendered safely."""


@dataclass(frozen=True)
class RenderedEmailTemplate:
    html: str
    text: str


def _load_template(template_name: str, suffix: str) -> str:
    path = _TEMPLATE_DIR / f"{template_name}.{suffix}"
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EmailTemplateError(
            f"{template_name} email template {suffix} part is unavailable"
        ) from exc


def _render_part(
    *,
    template_name: str,
    source: str,
    variables: Mapping[str, str],
    html: bool,
) -> str:
    def replace(match: re.Match[str]) -> str:
        value = variables[match.group(1)]
        return escape(value, quote=True) if html else value

    rendered = _PLACEHOLDER_RE.sub(replace, source)
    if _PLACEHOLDER_RE.search(rendered):
        raise EmailTemplateError(
            f"{template_name} email template contains an unreplaced placeholder"
        )
    return rendered


def render_email_template(
    template_name: str,
    variables: Mapping[str, str],
) -> RenderedEmailTemplate:
    required = _TEMPLATE_VARIABLES.get(template_name)
    if required is None:
        raise EmailTemplateError(f"unknown email template: {template_name}")

    missing = sorted(required.difference(variables))
    if missing:
        raise EmailTemplateError(
            f"{template_name} email template missing variables: {', '.join(missing)}"
        )
    empty = sorted(
        name
        for name in required
        if not isinstance(variables[name], str) or not variables[name].strip()
    )
    if empty:
        raise EmailTemplateError(
            f"{template_name} email template empty variables: {', '.join(empty)}"
        )

    html_source = _load_template(template_name, "html")
    text_source = _load_template(template_name, "txt")
    declared = set(_PLACEHOLDER_RE.findall(html_source))
    declared.update(_PLACEHOLDER_RE.findall(text_source))
    if declared != set(required):
        missing_from_files = sorted(required.difference(declared))
        unexpected = sorted(declared.difference(required))
        details = []
        if missing_from_files:
            details.append(f"missing declarations: {', '.join(missing_from_files)}")
        if unexpected:
            details.append(f"unknown declarations: {', '.join(unexpected)}")
        raise EmailTemplateError(
            f"{template_name} email template contract mismatch ({'; '.join(details)})"
        )

    return RenderedEmailTemplate(
        html=_render_part(
            template_name=template_name,
            source=html_source,
            variables=variables,
            html=True,
        ),
        text=_render_part(
            template_name=template_name,
            source=text_source,
            variables=variables,
            html=False,
        ),
    )
