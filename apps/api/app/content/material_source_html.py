"""Source HTML rendering and shared inline serialization for the material converter."""

import html
from typing import Any

from app.content.material_blocks import (
    Code, Field, Heading, Inline, ListBlock, MaterialConversionError, Paragraph, Quote, Row, Table,
)
from app.content.source_html_rules import SOURCE_EMAIL_FIELDS, SourceHTMLValidationError
from app.core.source_html import validate_source_html

def source_document(blocks: list[Any], *, title: str, email: bool) -> str:
    fields = [block for block in blocks if isinstance(block, Field)]
    parts = [_source_block(block) for block in blocks if not isinstance(block, Field)]
    if email:
        order = {name: index for index, name in enumerate(SOURCE_EMAIL_FIELDS)}
        header = ''.join(f'<p data-field="{html.escape(field.name)}">{_inline_html(field.inlines)}</p>'
                         for field in sorted(fields, key=lambda field: order.get(field.name, len(order))))
        parts = [f'<header data-email>{header}</header>', '<section data-body>', *parts, '</section>']
    elif fields:
        parts.insert(0, ''.join(f'<p>{field.name.capitalize()}: {_inline_html(field.inlines)}</p>' for field in fields))
    body = "\n".join(parts)
    profile = 'email' if email else 'document'
    document = (f'<!DOCTYPE html>\n<html lang="en" data-profile="{profile}">\n<head>\n<meta charset="utf-8">\n<title>{html.escape(title)}</title>\n'
                f'</head>\n<body>\n<main>\n{body}\n</main>\n</body>\n</html>\n')
    try:
        validate_source_html(document)
    except SourceHTMLValidationError as exc:
        detail = f':{exc.detail}' if exc.rule.startswith('source_email_field_') and exc.detail else ''
        raise MaterialConversionError(f"material_conversion_invalid:{exc.rule}{detail}") from exc
    return document


def _source_block(block: Any) -> str:
    if isinstance(block, Heading):
        level = min(block.level, 4)
        return f"<h{level}>{_inline_html(block.inlines)}</h{level}>"
    if isinstance(block, Paragraph):
        return f"<p>{_inline_html(block.inlines)}</p>"
    if isinstance(block, ListBlock):
        tag = "ol" if block.ordered else "ul"
        start = f' start="{block.start}"' if block.ordered and block.start != 1 else ""
        items = "".join("<li>" + "".join(_inline_html(part.inlines) if isinstance(part, Paragraph) and part.tight
                                         else _source_block(part) for part in item) + "</li>" for item in block.items)
        return f"<{tag}{start}>{items}</{tag}>"
    if isinstance(block, Quote):
        return "<blockquote>" + "".join(_source_block(inner) for inner in block.blocks) + "</blockquote>"
    if isinstance(block, Code):
        return '<p>' + html.escape(block.text).replace('\n', '<br>') + '</p>'
    if isinstance(block, Table):
        head = f"<thead>{_source_row(block.head)}</thead>" if block.head else ""
        body = f"<tbody>{''.join(_source_row(row) for row in block.rows)}</tbody>" if block.rows else ""
        return f"<table>{head}{body}</table>"
    return "<hr>"


def _source_row(row: Row) -> str:
    cells = []
    for cell in row.cells:
        tag = "th" if cell.header else "td"
        cells.append(f"<{tag}>{_inline_html(cell.inlines)}</{tag}>")
    return f"<tr>{''.join(cells)}</tr>"


def _inline_html(inlines: tuple[Inline, ...]) -> str:
    parts = []
    for node in inlines:
        kind = node[0]
        if kind == "text":
            parts.append(html.escape(node[1], quote=False))
        elif kind == "br":
            parts.append("<br>")
        elif kind == "code":
            parts.append(html.escape(node[1], quote=False))
        elif kind == "link":
            inner = _inline_html(node[2])
            parts.append(f'<a href="{html.escape(node[1] or "")}">{inner}</a>')
        else:
            parts.append(f"<{kind}>{_inline_html(node[1])}</{kind}>")
    return "".join(parts)
