"""Local authoring warnings. Paths identify the evidence without quoting authored content."""

import json
import re
from pathlib import PurePosixPath

from lxml import html

YOU = re.compile(r'\[You\] <you@[^<>\s@]+>')
NUMBERED = re.compile(r'(?m)^[ \t]*(\d+)[.)][ \t]+\S')
RETIRED = re.compile(r'\buse the templates\b|\bencouraged to use the AI Assistant\b', re.I)
NAME = re.compile(r"\b[A-Z][a-z]+(?:[-'][A-Z][a-z]+)? [A-Z][a-z]+(?:[-'][A-Z][a-z]+)?\b")
IDENTIFIER = re.compile(r'\b(?:[A-Z]+(?:-[A-Z]+)*(?:-\d+|\d{3,})[A-Z0-9-]*|\d{5,})\b')


def _finding(rule, path, detail):
    return {'rule': rule, 'path': path, 'detail': detail}


def _briefs(manifest, count):
    attempts = manifest.get('authored_content', {}).get('attempts', {})
    for key, attempt in attempts.items():
        for index, variant in enumerate(attempt['variants']):
            path = f'manifest.yaml#authored_content.attempts.{key}.variants[{index}].prompt'
            prompt = str(variant['prompt']).strip()
            # A numbered ask may have a blank line before it. It belongs to the first paragraph.
            paragraphs = re.split(r'\n[ \t\r]*\n(?!\s*\d+[.)]\s)', prompt)
            if len(paragraphs) != 3:
                yield _finding('P14', path, 'Expected three paragraphs including the asks in the first.')
            elif not re.search(r'\be-?mail\b', paragraphs[1], re.I) or not re.search(
                    r'\b(?:minutes?|hours?)\b', paragraphs[2], re.I):
                yield _finding('P14', path, 'Expected the task email in paragraph two and the time limit in three.')
            numbers = NUMBERED.findall(paragraphs[0])
            expected = [str(i + 1) for i in range(count)] if count >= 2 else []
            if numbers != expected or numbers != NUMBERED.findall(prompt):
                yield _finding('P14', path, f'Expected {len(expected)} numbered asks in the first paragraph.')
            if RETIRED.search(prompt):
                yield _finding('P14', path, 'Retired template or Assistant instructions remain.')


def _email(path, headers, first, draft, primary):
    recipient = headers.get('to', '')
    if draft:
        if not YOU.fullmatch(headers.get('from', '')) or not recipient or '[You]' in recipient or 'you@' in recipient:
            yield _finding('P12', path, 'Expected [You] <you@domain> as sender and a recipient other than [You].')
        return
    if not (primary or '[You]' in recipient or 'you@' in recipient):
        return
    if not YOU.search(recipient):
        yield _finding('P10', path, 'Expected [You] <you@domain> in To.')
    if first != 'Hi,':
        yield _finding('P11', path, 'Expected Hi, on the first line.')


def _document(item, path):
    meta = item['metadata']
    draft = bool(meta.get('deliverable'))
    if draft and meta.get('deliverable_label') != PurePosixPath(meta['path']).name:
        yield _finding('P13', path + '.metadata.yaml', 'Draft basename differs from deliverable_label.')
    mode = meta.get('content_mode')
    if mode in ('source_html_v1', 'output_html_v1'):
        root = html.document_fromstring(item['content'])
        profile = root.get('data-profile')
        if profile not in ('email', 'document'):
            return
        headers = {p.get('data-field'): p.text_content().strip()
                   for p in root.xpath('//header[@data-email]//*[@data-field]')}
        body = root.xpath('//section[@data-body]' if profile == 'email' else '//main')
        blocks = [node for container in body for node in container.xpath('./p|./table|./ul|./ol|./blockquote')]
        # A source may use a paragraph containing only a line break as a spacer.
        for br in root.iter('br'):
            br.tail = '\n' + (br.tail or '')
        lines = [block.text_content().strip() for block in blocks
                 if draft or block.text_content().strip() or block.find('br') is None]
    elif mode == 'document_v1':
        # Historical replays read stored documents verbatim. The import still refuses them.
        document = json.loads(item['content'])
        profile = document['presentation_type']
        headers = {b['attributes']['field']: b['text'].strip() for b in document['blocks']
                   if b['block_type'] == 'email_header'}
        lines = [b['text'].strip() for b in document['blocks'] if b['block_type'] == 'paragraph']
    else:
        return
    if profile == 'email':
        first = lines[0].splitlines()[0] if lines and lines[0] else ''
        yield from _email(path, headers, first, draft, meta.get('primary_source'))
    # Blank paragraphs in a draft provide an editing target. Header-only drafts have none (L695).
    if draft and not lines:
        yield _finding('body', path, 'Draft has no editable body block.')
    elif not draft and '' in lines:
        yield _finding('body', path, 'Source has an empty body block.')


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _strings(child)


def _names(text):
    # Job titles in signature blocks are not people. A repeated organization or department
    # can also appear with a different capitalization in the second facts sheet.
    text = re.sub(r'\bTitle:[^\n"]+', '', text)
    return {name for name in NAME.findall(text)
            if not name.endswith((' Coordinator', ' Manager', ' Director', ' President', ' Member'))}


def _leftovers(unit, items, base):
    files = unit['files']
    binding = json.loads(files[unit['binding']])
    facts = {row['task']: '\n'.join(_strings(json.loads(files[row['approved']['file']])))
             for row in binding['facts']}
    if 1 not in facts or 2 not in facts:
        return
    words = set(re.findall(r"[\w'-]+", facts[2].casefold()))
    names = {name for name in _names(facts[1]) if not words.issuperset(name.casefold().split())}
    identifiers = set(IDENTIFIER.findall(facts[1])) - set(IDENTIFIER.findall(facts[2]))
    for item in items:
        content = item['content']
        if item['metadata'].get('content_mode') in ('source_html_v1', 'output_html_v1'):
            content = '\n'.join(html.document_fromstring(content).itertext())
        text = item['metadata'].get('path', '') + '\n' + content
        path = f'{base}/attempt_2/{item["file"]}'
        if names.intersection(_names(text)):
            yield _finding('leftovers', path, 'Check a name found only in Task 1 facts.')
        if identifiers.intersection(IDENTIFIER.findall(text)):
            yield _finding('leftovers', path, 'Check an identifier found only in Task 1 facts.')


def findings(bundle: dict) -> list[dict]:
    manifest = bundle['manifest']
    flow = manifest['flow_config']
    base = manifest['materials_dir']
    result = []
    if not flow.get('look'):
        result.append(_finding('look', 'manifest.yaml#flow_config.look', 'Missing scenario look.'))
    result.extend(_briefs(manifest, len(flow.get('deliverable_labels') or {})))
    for attempt, items in bundle['materials'].items():
        for item in items:
            result.extend(_document(item, f'{base}/{attempt}/{item["file"]}'))
    if bundle.get('scoring') and 'attempt_2' in bundle['materials']:
        result.extend(_leftovers(bundle['scoring'], bundle['materials']['attempt_2'], base))
    return result
