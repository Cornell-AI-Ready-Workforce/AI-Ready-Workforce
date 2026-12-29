"""Convert the plain materials of a staged scenario in place."""

import csv
import html
import io
import re
from pathlib import Path

from aiw_scoring.engine_api import RubricError, read_json
from markdown_it.rules_block.table import escapedSplit

from aiw_ops_lib.core import INPUT, OpsError
from aiw_ops_lib.scenario_bundles import _dump
from aiw_ops_lib.scenario_folder import METADATA
from app.content.formats.registry import is_access_marker
from app.content.material_blocks import _FIELD_LINE, _MARKDOWN
from app.content.material_conversion import MARKDOWN_TYPES, convert_material, converted_mode, reanchored_catalog
from app.content.source_html_rules import SOURCE_EMAIL_FIELDS, STAMP_KEY
from app.core.output_html import parse_output
from app.core.source_html import (
    _markdown_line, check_authored_source_profile, check_source_stamp, extract_source_text,
    render_source_text, static_source_stamp, validate_source_html,
)


def _line(value) -> bool:
    return isinstance(value, str) and value == value.strip() and len(value.splitlines()) == 1


def _email(content: str, draft: bool, path: str, warnings: list[dict]) -> str:
    try:
        mail = read_json(content)
    except RubricError as exc:
        raise ValueError(f'email JSON: {exc.code}') from None
    if not isinstance(mail, dict) or mail.keys() - {*SOURCE_EMAIL_FIELDS, 'body', 'signature', 'attachments'}:
        raise ValueError('expected an email object with known fields')
    headers = []
    for name in SOURCE_EMAIL_FIELDS:
        if name not in mail and name not in ('from', 'to', 'subject'):
            continue
        if not _line(mail.get(name)):
            raise ValueError(f'email needs a single line for {name}')
        if draft and name == 'date':
            raise ValueError('the system sets the draft date')
        headers.append(f'{name}: {mail[name]}')
    body = mail.get('body', '')
    if not isinstance(body, str) or (not draft and not body.strip()):
        raise ValueError('email body must be Markdown text')
    _check_markdown(body, path, warnings, email=True)
    parts = [body]
    signature = mail.get('signature', [])
    if not isinstance(signature, list) or any(s != '' and not _line(s) for s in signature):
        raise ValueError('email signature must be a list of lines')
    if signature:
        parts.append('\n'.join(_markdown_line(line) + '  ' if line else '' for line in signature))
    attachments = mail.get('attachments', [])
    if not isinstance(attachments, list) or not all(_line(name) for name in attachments):
        raise ValueError('email attachments must be a list of filenames')
    if attachments:
        parts.extend(['---', '\n'.join('- ' + _markdown_line(name) for name in attachments)])
    # A leading field name in the body or signature must not become an extra header.
    text = re.sub(r'^(\s*(?:from|to|cc|bcc|date|subject)):', r'\1\\:', '\n\n'.join(parts), flags=re.I)
    return '\n'.join(headers) + '\n\n' + text


def _sheet(content: str, metadata: dict, path: str, warnings: list[dict]) -> tuple[str, dict]:
    if metadata['artifact_type'] == 'xlsx':
        # Some saved sheets have a CSV display path but contain the workbook text format.
        lines = content.splitlines()
        if not lines or not lines[0].startswith('## Sheet:') or any(s.startswith('## Sheet:') for s in lines[1:]):
            raise ValueError('a CSV path needs exactly one sheet')
        stream = io.StringIO()
        writer = csv.writer(stream, lineterminator='\n')
        titles = []
        width = None
        for number, line in enumerate(lines[1:], 2):
            if not line:
                continue
            row = line.split('\t')
            if width is None:
                if len(row) == 1:
                    if line.strip():
                        titles.append(row)
                    continue
                if not line.strip():
                    raise ValueError(f'CSV column names missing on line {number}')
                width = len(row)
            if len(row) != width:
                raise ValueError(f'Sheet row has the wrong number of cells on line {number}')
            writer.writerow(row)
        if width is None:
            raise ValueError('CSV column names missing')
        # Title rows become notes below the data. Keep the result a rectangular CSV.
        writer.writerows(row + [''] * (width - 1) for row in titles)
        return stream.getvalue(), {**metadata, 'artifact_type': 'csv'}
    reader = csv.reader(io.StringIO(content, newline=''), strict=True)
    try:
        header = next(reader, None)
        if not header or not any(header) or content.startswith('## Sheet:') or '\t' in header[0]:
            raise ValueError('expected a CSV header first')
        line = reader.line_num + 1
        uneven = 0
        examples = []
        for row in reader:
            if len(row) != len(header):
                uneven += 1
                if len(examples) < 3:
                    examples.append(f'Line {line} has {len(row)}.')
            line = reader.line_num + 1
    except csv.Error:
        raise ValueError(f'invalid CSV near line {reader.line_num}') from None
    if uneven:
        rows = 'row' if uneven == 1 else 'rows'
        cells = 'cell' if len(header) == 1 else 'cells'
        warnings.append({
            'rule': 'csv_row_width', 'path': path,
            'detail': f'{uneven} uneven CSV {rows}. The header has {len(header)} {cells}. ' + ' '.join(examples),
        })
    return content, metadata


def _width(line: str) -> int:
    cells = escapedSplit(line.strip())
    if cells and not cells[0]:
        cells.pop(0)
    if cells and not cells[-1]:
        cells.pop()
    return len(cells)


def _body_start(lines: list[str]) -> int:
    # Markdown mail accepts blank lines between the leading fields.
    for index, line in enumerate(lines):
        if line.strip() and not _FIELD_LINE.fullmatch(line.strip()):
            return index
    return len(lines)


def _mail_body(content: str) -> str:
    lines = content.split('\n')
    return '\n'.join(lines[_body_start(lines):])


def _keep_body_date(content: str) -> str:
    # The converter drops the date field of a draft, and the parser also reads a field after a blank line.
    lines = content.split('\n')
    fields = [index for index in range(_body_start(lines)) if lines[index].strip()]
    for index in fields:
        if not lines[index].strip().lower().startswith('date:'):
            continue
        if index == fields[0] or index != fields[-1] or lines[index - 1].strip():
            raise ValueError(f'the system sets the draft date; remove the date on line {index + 1}, '
                             'or write Date\\: to keep it in the body')
        lines[index] = lines[index].lstrip().replace(':', '\\:', 1)
    return '\n'.join(lines)


def _check_markdown(content: str, path: str, warnings: list[dict], *, email: bool) -> None:
    # The parser truncates or pads rows. Its maps identify the original lines, even inside lists and quotes.
    lines = content.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    tokens = _MARKDOWN.parse(content)
    location = 'body line' if email else 'line'
    for index, token in enumerate(tokens):
        if token.type == 'table_open':
            width = 0
        elif token.type == 'th_open':
            width += 1
        elif token.type == 'tr_open' and width:
            row = token.map[0]
            line = lines[row].lstrip(' \t>')
            if _width(line) != width:
                raise ValueError(f'Markdown table has the wrong number of cells on {location} {row + 1}')
        elif token.type == 'fence' and email:
            # The map includes the opening and closing lines. The content excludes both.
            start, end = token.map
            if end - start == len(token.content.splitlines()) + 1:
                warnings.append({
                    'rule': 'unclosed_mail_fence', 'path': path,
                    'detail': f'The code fence on body line {start + 1} has no closing line.',
                })
        elif token.type == 'paragraph_open':
            # Without a separator the parser treats consecutive pipe rows as ordinary prose.
            previous_row = False
            for offset, line in enumerate(tokens[index + 1].content.split('\n')):
                pipe_row = _width(line) > 1 or (line.startswith('|') and line.endswith('|'))
                if previous_row and pipe_row:
                    number = token.map[0] + offset + 1
                    warnings.append({
                        'rule': 'missing_table_separator', 'path': path,
                        'detail': f'A Markdown table may need a separator on body line {number}.',
                    })
                    break
                previous_row = pipe_row


def _material(item: dict, pulled: bool, original: Path, path: str, warnings: list[dict]) -> tuple[str, dict]:
    content, meta = item['content'], item['metadata']
    mode = meta.get('content_mode')
    if mode == 'source_html_v1':
        validate_source_html(content)
        check_authored_source_profile(content)
        check_source_stamp(content, meta)
        if original.read_bytes() != content.encode():
            stamp = static_source_stamp(content)
            if stamp is not None:
                meta = {**meta, STAMP_KEY: stamp}
        return content, meta
    if mode == 'output_html_v1' or item['id'] in ('ai_use_policy', 'consent') or meta.get('candidate_visible') is not True:
        return content, meta
    if not mode and item['file'].endswith('.email.json') and meta.get('presentation_type') != 'email':
        raise ValueError('a plain email needs presentation_type: email')
    workbook_text = meta['artifact_type'] == 'xlsx' and item['title'].lower().endswith('.csv')
    if meta['artifact_type'] == 'csv' or (workbook_text and not pulled):
        return _sheet(content, meta, path, warnings)
    if meta['artifact_type'] == 'xlsx' and item['title'].lower().endswith('.xlsx'):
        if not content.startswith('## Sheet:'):
            warnings.append({'rule': 'missing_sheet_heading', 'path': path,
                             'detail': 'The workbook does not start with a ## Sheet: heading.'})
        return content, meta
    markdown = str(meta['artifact_type']).lower() in MARKDOWN_TYPES
    if markdown and not meta.get('ai_draft'):
        if content.startswith('\ufeff'):
            warnings.append({'rule': 'markdown_bom', 'path': path,
                             'detail': 'The Markdown source starts with a byte-order mark.'})
        if not content.strip():
            warnings.append({'rule': 'empty_markdown', 'path': path, 'detail': 'The Markdown source is empty.'})
    email = meta.get('presentation_type') == 'email'
    if meta['artifact_type'] == 'json' and email:
        content = _email(content, bool(meta.get('ai_draft')), path, warnings)
        meta = {**meta, 'artifact_type': 'md'}
    # A pull can intentionally retain Markdown sources as authored.
    preserve = pulled and (not mode or is_access_marker(mode)) and all(
        meta.get(key) is None for key in ('presentation_type', 'meta'))
    if preserve or converted_mode(item['id'], meta) is None:
        if pulled and markdown:
            warnings.append({'rule': 'unconverted_markdown', 'path': path,
                             'detail': 'This visible Markdown file stays as authored in the pull.'})
        if workbook_text:
            warnings.append({'rule': 'unconverted_sheet', 'path': path,
                             'detail': 'This visible workbook text with a CSV path stays as authored in the pull.'})
        return content, meta
    if markdown:
        if email and converted_mode(item['id'], meta) == 'output_html_v1':
            content = _keep_body_date(content)
        _check_markdown(_mail_body(content) if email else content, path, warnings, email=email)
    body, converted = convert_material(item['id'], item['title'], content, meta)
    source = converted['content_mode'] == 'source_html_v1'
    if 'meta' in converted:
        line = converted.pop('meta')
        if not _line(line) or '</h1>' not in body or meta.get('presentation_type') == 'email':
            raise ValueError('meta needs one line and a document heading')
        element = '<p data-meta>' if source else '<p data-meta data-id="meta">'
        body = body.replace('</h1>', '</h1>\n' + element + html.escape(line) + '</p>', 1)
        if source:
            converted[STAMP_KEY] = static_source_stamp(body)
        else:
            parse_output(body)
    if source:
        check_authored_source_profile(body)
    return body, converted


def convert(root: Path, source: Path, groups: dict, *, pulled: bool) -> list[dict]:
    warnings = []
    for attempt, items in groups.items():
        texts = {}
        for item in items:
            target = root / attempt / item['file']
            relative = str(target.relative_to(root.parent))
            try:
                body, metadata = _material(item, pulled, source / attempt / item['file'], relative, warnings)
            except ValueError as exc:
                raise OpsError(f'{root}/{attempt}/{item["file"]}: {exc}', INPUT) from None
            if body != item['content']:
                target.write_bytes(body.encode())
                if metadata.get('content_mode') == 'source_html_v1':
                    texts[item['id']] = render_source_text(extract_source_text(body))
            if metadata != item['metadata']:
                target.with_name(target.name + METADATA).write_text(_dump({'id': item['id'], **metadata}))
        for item in items:
            path = root / attempt / (item['file'] + METADATA)
            try:
                updated = reanchored_catalog(item['metadata'], texts) if texts else None
            except ValueError as exc:
                raise OpsError(f'{path}: {exc}', INPUT) from None
            if updated is not None:
                path.write_text(_dump({'id': item['id'], **updated}))
    return warnings
