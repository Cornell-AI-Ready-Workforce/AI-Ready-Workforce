"""The scoring/ folder of a scenario bundle folder: the scoring unit (app/schemas/scoring_units.py).

scoring/unit.yaml holds the unit keys except files; scoring/PATH holds the text of unit file PATH, byte for byte.
No scoring/ folder means a bundle with no unit. The folder holds no symbolic links.
"""

import json
from pathlib import Path, PurePosixPath

from aiw_ops_lib.core import INPUT, OpsError

FOLDER, UNIT = 'scoring', 'unit.yaml'
# The server's canonical form leaves these out when they are null; the folder form does the same.
OPTIONAL = ('tiers', 'wording', 'dimensions')


def wording_review(unit: dict | None) -> dict:
    if unit is None:
        return {}
    try:
        data = json.loads(unit['files'].get(unit['rubric'], 'null'))
        if not isinstance(data, dict) or not unit.get('wording'):
            return {}
        wording = json.loads(unit['files'][unit['wording']])
        items = {row['id']: row for row in data.get('items', ())}
        rows = [{'id': item, 'question': row['question'], 'phrase': row['phrase'],
                 'nested_in': row.get('nested_in'),
                 'judge': items.get(item, {}).get('judge', {}).get('text', {}).get('file')}
                for item, row in wording.items()]
        return {'wording': rows} if rows else {}
    except (ValueError, KeyError, TypeError, AttributeError):
        # The server owns unit refusals; the review must not block its request.
        return {}


def _path(value) -> PurePosixPath:
    path = PurePosixPath(value) if isinstance(value, str) else None
    if (path is None or path.is_absolute() or str(path) != value or value in ('', '.') or '..' in path.parts
            or value == UNIT):
        raise OpsError(f'scoring file {value!r} is not a safe relative path.', INPUT)
    return path


def taken(layout: tuple[str, str]) -> bool:
    """True when materials_dir or publish_template is the scoring folder, also on a case-insensitive disk."""
    return any(name.casefold() == FOLDER for name in layout)


def _taken_error() -> OpsError:
    return OpsError(f'manifest materials_dir and publish_template must not be {FOLDER}, in any letter case, '
                    'in a bundle with a scoring unit.', INPUT)


def _plain(path: Path, inside: Path) -> None:
    # A link can point outside the folder; pull would also write a plain file in its place.
    if path.is_symlink():
        raise OpsError(f'{path} is a symbolic link; put the file or folder itself in the scoring folder.', INPUT)
    if not path.resolve().is_relative_to(inside):
        raise OpsError(f'{path} resolves outside {inside}.', INPUT)


def read(root: Path, load_mapping, layout: tuple[str, str]) -> dict | None:
    """The unit in root/scoring, or None. load_mapping(path, required=...) reads a YAML mapping.

    layout is (materials_dir, publish_template). When one of them takes the name, the folder holds no unit.
    """
    folder = root / FOLDER
    if taken(layout):
        # A valid materials folder has no top-level file (an attempt folder may be named unit.yaml), and a publish
        # file has no children, so a unit.yaml file or link here is a unit.
        if (folder / UNIT).is_file() or (folder / UNIT).is_symlink():
            raise _taken_error()
        return None
    _plain(folder, root.resolve())
    if not folder.is_dir():
        return None
    inside = folder.resolve()
    # Finder and editors add hidden files such as .DS_Store; skip them as the material reader does. The reader
    # never opens a hidden entry, so an editor lock link (.#name) does not block a read.
    entries = [path for path in sorted(folder.rglob('*'))
               if not any(part.startswith('.') for part in path.relative_to(folder).parts)]
    for path in entries:
        _plain(path, inside)
    unit = load_mapping(folder / UNIT, required=True)
    if 'files' in unit:
        raise OpsError(f'{folder / UNIT} must not hold files; put each unit file under {folder}.', INPUT)
    files = {}
    for path in entries:
        relative = PurePosixPath(path.relative_to(folder).as_posix())
        if path.is_dir() or str(relative) == UNIT:
            continue
        try:
            # Bytes, not read_text: newline translation would change a file with CR LF line ends.
            files[str(relative)] = path.read_bytes().decode('utf-8')
        except UnicodeDecodeError:
            raise OpsError(f'{path} is not UTF-8 text.', INPUT) from None
    kept = {key: value for key, value in unit.items() if not (key in OPTIONAL and value is None)}
    return {**kept, 'files': files}


def render(unit: dict, dump, layout: tuple[str, str]) -> dict[PurePosixPath, str]:
    """Every file of the scoring folder, by path relative to the bundle folder."""
    if taken(layout):
        raise _taken_error()
    files = {PurePosixPath(FOLDER, UNIT): dump({key: value for key, value in unit.items() if key != 'files'})}
    for name, text in unit['files'].items():
        files[PurePosixPath(FOLDER, _path(name))] = text
    return files
