"""`output_html_v1`: documents, emails and decks (architecture/output-html-v1.md).

Every write validates and stores the canonical HTML. `read_text` returns that
HTML; every other text projection is `render_output_markdown`, so scoring and
submission read the same text. Candidates save `output_transaction_v1`.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, NamedTuple

from lxml import etree, html

from app.content.formats.plain import retained
from app.content.formats.profiles import html_profile
from app.content.formats.spec import EmployerView, FormatContentError, FormatProfile, FormatSpec, OUTPUT_SAVE
from app.content.output_html_rules import OutputHTMLValidationError
from app.core.output_html import canonicalize_output, canonicalize_output_tree, parse_output, serialize_output
from app.core.output_html_text import extract_output_text, render_output_markdown


class OutputContentError(FormatContentError):
    """A body that breaks the output contract; `error` keeps the rule and its location fields."""

    def __init__(self, error: OutputHTMLValidationError) -> None:
        self.error = error
        super().__init__(f"output_html_invalid:{error.rule}")


# Inside `shared_parses()` one Assistant change parses each body once: canonical_write validates
# and canonicalizes it, the change preview reads it, and storage writes it again. An entry maps an
# exact body to its canonical form (None until a write asks), its Markdown, and the validated
# tree a read built (until a write serializes it). All are pure functions of that string, so a hit
# returns what a new parse returns. The scope belongs to one call chain (a context variable) and
# is dropped when the change ends, so no body outlives it or reaches another request.
class _Parsed(NamedTuple):
    canonical: str | None
    markdown: str
    root: html.HtmlElement | None


_scope: ContextVar[dict[str, _Parsed] | None] = ContextVar("output_html_parses", default=None)


@contextmanager
def shared_parses() -> Iterator[None]:
    token = _scope.set({})
    try:
        yield
    finally:
        _scope.reset(token)


def _scoped(content: Any) -> dict[str, _Parsed] | None:
    return _scope.get() if isinstance(content, str) else None


def canonicalize_assistant_write(content: str) -> tuple[str, list[dict]]:
    """Repair and validate once; subsequent preview and storage reuse canonical bytes."""
    repairs: list[dict] = []
    root, canonical = canonicalize_output_tree(content, repairs=repairs)
    result = canonical.decode('utf-8')
    if (scope := _scoped(content)) is not None:
        parsed = _Parsed(result, render_output_markdown(extract_output_text(root)), None)
        # The original body may still be invalid on an excluded surface. Cache only
        # validated bytes, so a later non-repairing write cannot accept it by alias.
        scope[result] = parsed
    return result, repairs


def _canonical(content: str, scope: dict[str, _Parsed]) -> str:
    parsed = scope.get(content)
    if parsed is not None and parsed.canonical is not None:
        return parsed.canonical
    try:
        if parsed is not None and parsed.root is not None:
            # parse_output(size_guard=False) already ran every rule on this tree; serialize_output
            # runs them again with the size guard, as canonicalize_output does after its parse.
            canonical, text = serialize_output(parsed.root), parsed.markdown
        else:
            root, canonical = canonicalize_output_tree(content)
            text = render_output_markdown(extract_output_text(root))
    except OutputHTMLValidationError as exc:
        raise OutputContentError(exc) from exc
    result = canonical.decode("utf-8")
    scope[content] = _Parsed(result, text, None)
    return result


def validate(content: Any, metadata: Mapping | None) -> None:
    """Every rule but the size guard; canonicalize applies it to the bytes it returns, so a write
    serializes once. In a shared scope it canonicalizes at once, which canonicalize then reuses:
    the same rules run, so the refusal is the one canonicalize would return."""
    if (scope := _scoped(content)) is not None:
        _canonical(content, scope)
        return
    try:
        parse_output(content, size_guard=False)
    except OutputHTMLValidationError as exc:
        raise OutputContentError(exc) from exc


def canonicalize(content: Any, metadata: Mapping | None) -> str:
    if (scope := _scoped(content)) is not None:
        return _canonical(content, scope)
    try:
        return canonicalize_output(content).decode("utf-8")
    except OutputHTMLValidationError as exc:
        raise OutputContentError(exc) from exc


def markdown(content: Any) -> str:
    scope = _scoped(content)
    if scope is not None and content in scope:
        return scope[content].markdown
    # Stored bodies passed the size guard when written; a read serializes nothing.
    root = parse_output(content, size_guard=False)
    text = render_output_markdown(extract_output_text(root))
    if scope is not None:
        scope[content] = _Parsed(None, text, root)
    return text


def read_text(content: Any) -> str:
    """Stored bodies are canonical, so `read` returns them unchanged."""
    return content


def profile(content: Any, metadata: Mapping | None) -> FormatProfile | None:
    return html_profile(content, ("document", "email", "deck"))


def employer_view(content: Any) -> EmployerView:
    """Employer reports show the Markdown; the HTML is not an employer surface yet (`content_html` null)."""
    try:
        return EmployerView(markdown(content), {}, None, False)
    except OutputHTMLValidationError:
        # As for decks (L199): an invalid stored body is flagged and only its text is recovered.
        try:
            root = html.document_fromstring(content if content.strip() else "<html></html>")
            recovered = render_output_markdown(extract_output_text(root))
        except (etree.ParserError, ValueError, TypeError, AttributeError, KeyError, StopIteration):
            recovered = ""
        return EmployerView(recovered, {}, None, True)


SPEC = FormatSpec(
    format_id="output_html_v1",
    save_shapes=OUTPUT_SAVE,
    validate=validate,
    canonicalize=canonicalize,
    profile=profile,
    read_text=read_text,
    grep_text=markdown,
    submission_markdown=retained(markdown),
    scoring_text=markdown,
    material_scoring_text=markdown,
    feedback_evidence_text=markdown,
    document_text=markdown,
    segment_text=markdown,
    preview_text=markdown,
    employer_view=employer_view,
)
