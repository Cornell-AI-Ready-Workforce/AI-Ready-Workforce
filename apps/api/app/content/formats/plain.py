"""Projections that do not depend on the format: today's generic branches.

Text, data, binary and document bodies share them. Their document_v1 handling
checks the body shape, as the callers did before the registry. Only the
approved byte changes in architecture/workspace-formats.md moved their bytes.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from app.content.document_operations import document_v1_to_markdown
from app.content.formats.profiles import no_profile
from app.content.formats.spec import EmployerView, FormatSpec, NO_SAVE, Projection
from app.schemas.documents import is_document_v1


def no_contract(content: Any, metadata: Mapping | None) -> None:
    """Text, data and purged formats have no write-time content contract today."""


def unchanged(content: Any, metadata: Mapping | None) -> Any:
    return content


def markdown_or_json(content: Any) -> str:
    """Assistant read pages and grep lines (ai_assistant_tools)."""
    if isinstance(content, str):
        return content
    if is_document_v1(content):
        return document_v1_to_markdown(content)
    return json.dumps(content, ensure_ascii=False, indent=2, sort_keys=True, default=str)


def submission_markdown(content: Any) -> str:
    """The submitted Markdown; its JSON escapes non-ASCII text (cowork_brief)."""
    if isinstance(content, str):
        return content
    if is_document_v1(content):
        return document_v1_to_markdown(content)
    return json.dumps(content, indent=2, sort_keys=True, default=str)


def retained(project: Projection) -> Projection:
    """Submit a purged body (None) as an empty section, as the employer report shows it."""
    def submitted(content: Any) -> str:
        return "" if content is None else project(content)
    return submitted


def scoring_text(content: Any) -> str:
    """Saved-revision evidence keeps raw bodies (scoring_input)."""
    return content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, sort_keys=True)


def block_text(content: dict[str, Any]) -> str:
    return "\n".join(
        block["text"]
        for block in content["blocks"]
        if isinstance(block.get("text"), str)
    )


_FROZEN_EVIDENCE_TEXT: ContextVar[bool] = ContextVar("frozen_moves_text", default=False)


@contextmanager
def evidence_text_mode(*, frozen: bool) -> Iterator[None]:
    """Select frozen text within the block so stored price-catalog quotes still match."""
    token = _FROZEN_EVIDENCE_TEXT.set(frozen)
    try:
        yield
    finally:
        _FROZEN_EVIDENCE_TEXT.reset(token)


def values_text(value: Any) -> str:
    """Keep only string values to match stored quotes and preserve the recorded
    bytes for session segments and binary evidence. Change these bytes only
    with approval.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        if isinstance(value.get("blocks"), list):
            return block_text(value)
        return "\n".join(values_text(child) for child in value.values() if isinstance(child, (str, dict, list)))
    if isinstance(value, list):
        return "\n".join(values_text(child) for child in value)
    return ""


def evidence_block_text(content: dict[str, Any]) -> str:
    """Keep email field labels and omit formatting marks in evidence text."""
    blocks = [block for block in content["blocks"] if isinstance(block.get("text"), str)]
    parts: list[str] = []
    for block in blocks:
        text = block["text"]
        if block.get("block_type") == "email_header":
            text = f"{block['attributes']['field'].capitalize()}: {text}"
        parts.append(text)
    return "\n".join(parts)


def evidence_text(value: Any, *, document: bool = False) -> str:
    """Keep strings as written and render other JSON values by scalar leaf.

    Only a recognized document reads as blocks: a body that declares `document_v1` with its fields,
    and a body the resolver recognized by its content mode alone (`document=True`) as block text.
    """
    if _FROZEN_EVIDENCE_TEXT.get():
        return values_text(value)
    if isinstance(value, str):
        return value
    if is_document_v1(value) and isinstance(value.get("blocks"), list):
        return evidence_block_text(value)
    if document and isinstance(value, dict) and isinstance(value.get("blocks"), list):
        return block_text(value)
    if value is None:
        return ""
    lines: list[str] = []
    _leaf_lines(value, "", lines)
    return "\n".join(lines)


def _leaf_lines(value: Any, path: str, lines: list[str]) -> None:
    """One line per scalar leaf, without commas or brackets, so a line diff never re-attributes an unchanged leaf.

    An object leaf is `key.path: value`; `[]` marks array membership without an index, so
    inserting an element shifts nothing (`a[].b: 1`). A run of scalar array elements follows one
    `key.path[]:` line as `- value` lines. Each object or array element starts after one blank
    line. Values are JSON scalars with every line separator escaped, so a string never fakes
    structure and is never parsed again.
    """
    if isinstance(value, dict) and value:
        for key, child in value.items():
            name = _leaf_key(key)
            _leaf_lines(child, f"{path}.{name}" if path else name, lines)
    elif isinstance(value, list) and value:
        member = f"{path}[]"
        in_run = False
        for item in value:
            if isinstance(item, (dict, list)) and item:
                lines.append("")
                _leaf_lines(item, member, lines)
                in_run = False
                continue
            if not in_run:
                lines.append(f"{member}:")
                in_run = True
            lines.append(f"- {_json_scalar(item)}")
    else:
        lines.append(f"{path}: {_json_scalar(value)}" if path else _json_scalar(value))


# str.splitlines() separators that json.dumps leaves literal with ensure_ascii=False.
_UNESCAPED_LINE_BREAKS = {"\x85": "\\u0085", "\u2028": "\\u2028", "\u2029": "\\u2029"}
_LINE_BREAKS = "\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029"


def _json_scalar(value: Any) -> str:
    """A JSON value on one line: json.dumps escapes the other line separators."""
    text = json.dumps(value, ensure_ascii=False)
    for character, escaped in _UNESCAPED_LINE_BREAKS.items():
        text = text.replace(character, escaped)
    return text


def _leaf_key(key: Any) -> str:
    """A key as written; JSON-quoted when it is empty or could read as path or line structure."""
    text = str(key)
    plain_key = text and not text.startswith("-") and not any(mark in text for mark in ':."[]' + _LINE_BREAKS)
    return text if plain_key else _json_scalar(text)


def _json_values(content: Any) -> Any:
    """A JSON object or array string parsed; any other body unchanged."""
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except ValueError:
            return content
        return parsed if isinstance(parsed, (dict, list)) else content
    return content


def document_text(content: Any, *, document: bool = False) -> str:
    """Read JSON containers as values for steps scoring, feedback chat, and price-catalog quote checks."""
    return evidence_text(_json_values(content), document=document)


def data_evidence_text(content: Any) -> str:
    """Render JSON and workbook evidence the same whether saved as JSON text or a parsed value.

    Frozen evidence preserves string bodies as written.
    """
    if _FROZEN_EVIDENCE_TEXT.get() or not isinstance(content, str):
        return evidence_text(content)
    return _data_text(content)


def data_document_text(content: Any) -> str:
    """Render JSON and workbook documents as evidence text. Frozen mode reads container string values only."""
    if _FROZEN_EVIDENCE_TEXT.get() or not isinstance(content, str):
        return document_text(content)
    return _data_text(content)


def _data_text(text: str) -> str:
    """JSON text as its value: a container in leaf lines, a scalar root JSON-encoded; other text as is."""
    try:
        parsed = json.loads(text)
    except ValueError:
        return text
    return evidence_text(parsed) if isinstance(parsed, (dict, list)) else _json_scalar(parsed)


def frozen_document_text(content: Any) -> str:
    """Keep only string values for session segments and binary documents."""
    return values_text(_json_values(content))


def preview_text(content: Any) -> str:
    """Change-set compile previews (candidate_workspace_change_compilers)."""
    return block_text(content) if is_document_v1(content) else str(content)


def employer_view(content: Any) -> EmployerView:
    """Employer report text for a retained body (employer_read_models)."""
    if isinstance(content, str):
        return EmployerView(content, {}, None, False)
    markdown = (
        document_v1_to_markdown(content)
        if is_document_v1(content)
        else json.dumps(content, indent=2, sort_keys=True, default=str)
    )
    return EmployerView(markdown, content if isinstance(content, dict) else {"value": content}, None, False)


PROJECTIONS = dict(
    read_text=markdown_or_json,
    grep_text=markdown_or_json,
    submission_markdown=retained(submission_markdown),
    scoring_text=scoring_text,
    material_scoring_text=scoring_text,
    feedback_evidence_text=evidence_text,
    document_text=document_text,
    segment_text=frozen_document_text,
    preview_text=preview_text,
    employer_view=employer_view,
)


def plain_spec(format_id: str, save_shapes: frozenset[str] = NO_SAVE) -> FormatSpec:
    """A format with no write contract and the shared projections."""
    return FormatSpec(format_id=format_id, save_shapes=save_shapes, validate=no_contract,
                      canonicalize=unchanged, profile=no_profile, **PROJECTIONS)
