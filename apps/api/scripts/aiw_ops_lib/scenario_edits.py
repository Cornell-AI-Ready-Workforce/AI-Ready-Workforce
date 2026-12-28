"""Apply each recorded decision once, across all its named files."""

import re
from pathlib import Path

from aiw_scoring.engine_api import RubricError, read_json
from lxml import html
from markdown_it.rules_block.table import escapedSplit

from aiw_ops_lib.core import INPUT, OpsError
from aiw_ops_lib.scenario_folder import MANIFEST, METADATA, STATE, _layout, _yaml
from app.core.source_html import extract_source_text

FIELDS = {'files', 'old', 'new', 'reason', 'cause', 'decided_by'}
EDITS = 'edits.json'


def _validate(entry, number: int) -> None:
    prefix = f'edit {number}'
    if not isinstance(entry, dict) or set(entry) != FIELDS:
        raise OpsError(f'{prefix} needs exactly {", ".join(sorted(FIELDS))}', INPUT)
    files = entry['files']
    if (not isinstance(files, list) or not files or not all(isinstance(name, str) and name for name in files)
            or len(files) != len(set(files))):
        raise OpsError(f'{prefix}: files must be a nonempty list of distinct paths', INPUT)
    for field in ('old', 'reason', 'decided_by'):
        value = entry[field]
        if not isinstance(value, str) or not (value if field == 'old' else value.strip()):
            raise OpsError(f'{prefix}: {field} must be nonempty text', INPUT)
    if not isinstance(entry['new'], str) or entry['new'] == entry['old']:
        raise OpsError(f'{prefix}: new must be text different from old', INPUT)
    if entry['cause'] not in ('tool', 'decision'):
        raise OpsError(f'{prefix}: cause must be tool or decision', INPUT)


def _labels(name: str, text: str) -> dict[str, list[str]]:
    labels = {}
    if text.lstrip().lower().startswith(('<!doctype html', '<html')):
        # The text projection loses the boundary between table rows.
        for row in html.document_fromstring(text).iter('tr'):
            cells = row.xpath('./th|./td')
            if len(cells) == 2:
                label = cells[0].text_content().strip(' \t\n:').casefold()
                if label:
                    labels.setdefault(label, []).append(cells[1].text_content().strip())
        text = extract_source_text(text)['text']
    elif name.endswith('.email.json'):
        try:
            data = read_json(text)
        except RubricError as exc:
            raise OpsError(f'{name}: {exc.code}', INPUT) from None
        if isinstance(data, dict) and isinstance(data.get('body'), str):
            text = data['body']
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for index, line in enumerate(lines):
        cells = escapedSplit(line.strip('|'))
        if len(cells) == 2:
            label, value = cells
        else:
            label, colon, value = line.partition(':')
            if not colon or value.startswith('//') or (label[-1:].isdigit() and value[:1].isdigit()):
                continue
        label = re.sub(r'^\d+[.)]\s+', '', label.strip(' \t*_-#:'))
        if not re.fullmatch(r"[\w &()'’/%,.\-]+", label):
            continue
        value = value.strip(' \t*_')
        if not value and index + 1 < len(lines):
            value = lines[index + 1]
        labels.setdefault(label.casefold(), []).append(value)
    return labels


def _peer(root: Path, materials: str, path: Path) -> Path | None:
    if (len(path.parts) < 3 or path.parts[0] != materials or path.name.endswith(METADATA)
            or path.parts[1] not in ('attempt_1', 'attempt_2')):
        return None
    other = 'attempt_2' if path.parts[1] == 'attempt_1' else 'attempt_1'
    folder = root / materials / other
    same_name = folder.joinpath(*path.parts[2:])
    if same_name.is_file():
        return same_name
    # A pair can have different filenames but share a material id.
    metadata = _yaml(root / (str(path) + METADATA), required=True)
    for sidecar in folder.rglob(f'*{METADATA}'):
        if _yaml(sidecar, required=True).get('id') == metadata.get('id'):
            return sidecar.with_name(sidecar.name.removesuffix(METADATA))
    return None


def _warnings(root: Path, materials: str, originals: dict) -> list[dict]:
    # Compare each labelled line after all edits. Both files can change while only one line changes.
    warnings = []
    for name, before in originals.items():
        peer = _peer(root, materials, Path(name))
        if peer is None:
            continue
        other = str(peer.relative_to(root))
        after = _labels(name, (root / name).read_text())
        current = peer.read_text()
        unchanged = _labels(other, originals.get(other, current))
        final = _labels(other, current)
        previous = _labels(name, before)
        for label in sorted(previous.keys() | after.keys()):
            if label in previous and label not in unchanged:
                continue
            if previous.get(label) != after.get(label) and unchanged.get(label) == final.get(label):
                warnings.append({'rule': 'one_task', 'path': other,
                                 'detail': f'Label "{label}" changed in {name} only.'})
    return sorted(warnings, key=lambda row: row['path'])


def apply(root: Path) -> tuple[list[dict], list[dict]]:
    record = root / EDITS
    if not record.exists():
        return [], []
    try:
        entries = read_json(record.read_bytes().decode())
    except RubricError as exc:
        raise OpsError(f'edits.json: {exc.code}', INPUT) from None
    except UnicodeError:
        raise OpsError('edits.json needs valid UTF-8 JSON', INPUT) from None
    if not isinstance(entries, list):
        raise OpsError('edits.json needs an array of edits', INPUT)
    materials, _ = _layout(_yaml(root / MANIFEST, required=True))
    # Match exact directory entries, even on a case-insensitive filesystem.
    files = {str(p.relative_to(root)): p for p in root.rglob('*') if p.is_file() and p != record and p != root / STATE}
    originals = {}
    changes = []
    for number, entry in enumerate(entries, 1):
        _validate(entry, number)
        for name in entry['files']:
            path = files.get(name)
            if path is None:
                raise OpsError(f'edit {number}: no editable file {name}', INPUT)
            sidecar = path if name.endswith(METADATA) else path.with_name(path.name + METADATA)
            if sidecar.is_file() and str(_yaml(sidecar, required=True).get('id')).strip() in ('ai_use_policy', 'consent'):
                raise OpsError(f'edit {number}: immutable policy file {name}', INPUT)
            try:
                text = path.read_bytes().decode()
            except UnicodeError:
                raise OpsError(f'edit {number}: {name} needs UTF-8 text', INPUT) from None
            if entry['old'] not in text:
                raise OpsError(f'edit {number} matched nothing in {name}', INPUT)
            originals.setdefault(name, text)
            path.write_bytes(text.replace(entry['old'], entry['new']).encode())
        changes.append({'number': number, 'cause': entry['cause'], 'files': entry['files']})
    record.unlink()
    return changes, _warnings(root, materials, originals)
