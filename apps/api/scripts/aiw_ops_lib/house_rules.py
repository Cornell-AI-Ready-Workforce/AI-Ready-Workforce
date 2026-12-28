"""Local authoring warnings. Paths identify the evidence without quoting authored content."""

import json
import re
from pathlib import PurePosixPath

from lxml import html

from app.core.source_html import extract_source_text, render_source_text

YOU = re.compile(r'\[You\] <you@[^<>\s@]+>')
YOU_ADDRESS = re.compile(r'(?:^|[<\s,;])you@', re.I)
ADDRESS = re.compile(r'[^\s<>,;@]+@[^\s<>,;@]+')
NUMBERED = re.compile(r'(?m)^[ \t]*(\d+)[.)][ \t]+\S')
RETIRED = re.compile(r'\buse the templates\b|\bencouraged to use the AI Assistant\b', re.I)
POSSESSIVE = re.compile(r"['’]s\b")
NAME_PART = r"[^\W\d_]+(?:[-'’][^\W\d_]+)*"
NAME = re.compile(rf"(?<![\w'’-])(?=({NAME_PART}) (?:de )?({NAME_PART})(?![\w'’-]))")
IDENTIFIER = re.compile(r'\b(?:[A-Z]+(?:-[A-Z]+)*(?:-\d+|\d{3,})[A-Z0-9-]*|\d{5,})\b')


def _finding(rule, path, detail):
    return {'rule': rule, 'path': path, 'detail': detail}


def _prompts(manifest, key):
    attempt = manifest['authored_content']['attempts'].get(key)
    if attempt:
        for index, variant in enumerate(attempt['variants']):
            path = f'manifest.yaml#authored_content.attempts.{key}.variants[{index}].prompt'
            yield path, str(variant['prompt']).strip()


def _list_ends_paragraph(paragraph):
    for line in reversed(paragraph.splitlines()):
        if NUMBERED.match(line):
            return True
        if not line.startswith((' ', '\t')):
            return False
    return False


def _brief(path, prompt, count):
    # A numbered ask may have a blank line before it. It belongs to the first paragraph.
    paragraphs = re.split(r'\n[ \t\r]*\n(?!\s*\d+[.)]\s)', prompt)
    if len(paragraphs) != 3:
        yield _finding('P14', path, 'Expected three paragraphs including the asks in the first.')
    elif not re.search(r'\be-?mail\b', paragraphs[1], re.I) or not re.search(
            r'\b(?:minutes?|hours?)\b', paragraphs[2], re.I):
        yield _finding('P14', path, 'Expected the task email in paragraph two and the time limit in three.')
    numbers = NUMBERED.findall(prompt)
    if not numbers:
        if count >= 2:
            yield _finding('P14', path, f'This task has {count} deliverables. '
                           'Use a numbered list if they are separate asks.')
    elif numbers != NUMBERED.findall(paragraphs[0]) or not _list_ends_paragraph(paragraphs[0]):
        yield _finding('P14', path, 'The numbered list must end the first paragraph.')
    elif len(numbers) < 2 or numbers != [str(i + 1) for i in range(len(numbers))]:
        yield _finding('P14', path, 'Number two or more asks in order starting at 1.')
    if RETIRED.search(prompt):
        yield _finding('P14', path, 'Retired template or Assistant instructions remain.')


def _email(path, headers, first, draft, primary):
    recipient = headers.get('to', '')
    participant = '[You]' in recipient or YOU_ADDRESS.search(recipient)
    if draft:
        if not YOU.fullmatch(headers.get('from', '')) or not recipient or participant:
            yield _finding('P12', path, 'Expected [You] <you@domain> as sender and a recipient other than [You].')
        return
    # A primary request can have a placeholder instead of an address. Only To determines the group.
    if not (participant or primary) or len(ADDRESS.findall(recipient)) > 1:
        return
    if not YOU.fullmatch(recipient):
        yield _finding('P10', path, 'Expected [You] <you@domain> in To.')
    if not first.startswith('Hi,') or re.search(r'\[[^]]*\]', first):
        yield _finding('P11', path, 'Expected Hi, on the first line.')


def _document(item, path):
    meta = item['metadata']
    draft = bool(meta.get('deliverable'))
    if draft:
        title = PurePosixPath(item['title'])
        label = meta.get('deliverable_label')
        name = title.name
        # The workspace uses the extension to select the table view.
        if title.suffix in ('.csv', '.xlsx') and isinstance(label, str) and not label.endswith(title.suffix):
            name = title.stem
        if label != name:
            yield _finding('P13', path + '.metadata.yaml', 'Draft basename differs from deliverable_label.')
    mode = meta.get('content_mode')
    if mode in ('source_html_v1', 'output_html_v1'):
        root = html.document_fromstring(item['content'])
        profile = root.get('data-profile')
        if profile not in ('email', 'document'):
            return
        for br in root.iter('br'):
            br.tail = '\n' + (br.tail or '')
        headers = {p.get('data-field'): p.text_content().strip()
                   for p in root.xpath('//header[@data-email]//*[@data-field]')}
        body = root.xpath('//section[@data-body]' if profile == 'email' else '//main')
        selector = './/p|.//table|.//ul|.//ol|.//blockquote' if draft else './p'
        blocks = [node for container in body for node in container.xpath(selector)]
        # A source may use a paragraph containing only a line break as a spacer.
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
        yield from _email(path, headers, first, draft, meta.get('primary_source') is True)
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
    # Capitalization cannot reliably distinguish people from titles or organizations.
    # Overlapping pairs let a name follow another capitalized word.
    text = re.sub(r'\bTitle:[^\n"]+', '', text)
    text = POSSESSIVE.sub('', text)
    names = set()
    for match in NAME.finditer(text):
        first, last = match.groups()
        if last in ('Coordinator', 'Manager', 'Director', 'President', 'Member'):
            continue
        if first[0].isupper() and last[0].isupper() and not first.isupper() and not last.isupper():
            names.add(text[match.start(1):match.end(2)])
    return names


def _task_two_text(manifest, items):
    yield from _prompts(manifest, 'attempt_2')
    for item in items:
        content = item['content']
        if item['metadata'].get('content_mode') in ('source_html_v1', 'output_html_v1'):
            content = render_source_text(extract_source_text(content))
        path = f'{manifest["materials_dir"]}/attempt_2/{item["file"]}'
        yield path, item['title'] + '\n' + content


def _leftovers(unit, texts):
    files = unit['files']
    binding = json.loads(files[unit['binding']])
    facts = {row['task']: '\n'.join(_strings(json.loads(files[row['approved']['file']])))
             for row in binding['facts']}
    if 1 not in facts or 2 not in facts:
        return
    words = set(re.findall(r"[\w'’-]+", POSSESSIVE.sub('', facts[2]).casefold()))
    names = {name for name in _names(facts[1]) if not words.issuperset(name.casefold().split())}
    identifiers = set(IDENTIFIER.findall(facts[1])) - set(IDENTIFIER.findall(facts[2]))
    for path, text in texts:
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
    for attempt, items in bundle['materials'].items():
        count = sum(bool(item['metadata'].get('deliverable')) for item in items)
        for path, prompt in _prompts(manifest, attempt):
            result.extend(_brief(path, prompt, count))
        for item in items:
            result.extend(_document(item, f'{base}/{attempt}/{item["file"]}'))
    if bundle.get('scoring') and 'attempt_2' in bundle['materials']:
        result.extend(_leftovers(bundle['scoring'], _task_two_text(manifest, bundle['materials']['attempt_2'])))
    return result
