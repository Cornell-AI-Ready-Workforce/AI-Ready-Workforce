"""Read a scenario folder for authoring or comparison with a stored revision."""

import json
from pathlib import Path, PurePosixPath

import yaml

from aiw_ops_lib import scoring_folder
from aiw_ops_lib.core import INPUT, OpsError
from app.services.scenario_materials import authored_material_content
from scripts import scenario_material_files

MANIFEST, STATE = 'manifest.yaml', '.aiw-scenario.json'
METADATA = scenario_material_files.METADATA_SUFFIX


def _name(value, label: str, *, single: bool) -> str:
    path = PurePosixPath(value) if isinstance(value, str) else None
    if (path is None or path.is_absolute() or str(path) != value or value in ('', '.') or '..' in path.parts
            or (single and len(path.parts) != 1) or value.endswith(METADATA)):
        raise OpsError(f'{label} {value!r} is not a safe relative path.', INPUT)
    return value


def _layout(manifest: dict) -> tuple[str, str]:
    materials = _name(manifest.get('materials_dir'), 'manifest materials_dir', single=True)
    publish = _name(manifest.get('publish_template'), 'manifest publish_template', single=True)
    if len({materials, publish, MANIFEST, STATE}) != 4:
        raise OpsError('manifest materials_dir and publish_template must be distinct names.', INPUT)
    return materials, publish


def _yaml_error(message: str, exc: yaml.YAMLError) -> OpsError:
    # Parser text can quote authored values, such as an undefined alias; report the position and a repeated key only.
    mark = getattr(exc, 'problem_mark', None)
    at = f' at line {mark.line + 1}, column {mark.column + 1}' if mark else ''
    repeated = f': duplicate key {exc.key!r}' if isinstance(exc, scenario_material_files.DuplicateKeyError) else ''
    return OpsError(f'{message}{at}{repeated}.', INPUT)


def _yaml(path: Path, *, required: bool):
    scoring_folder.plain(path, path.parent.resolve())
    try:
        value = scenario_material_files.load_yaml(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        if required:
            raise OpsError(f'{path} is missing.', INPUT) from None
        return None
    except UnicodeDecodeError:
        raise OpsError(f'{path} is not UTF-8 text.', INPUT) from None
    except yaml.YAMLError as exc:
        raise _yaml_error(f'{path} is not valid YAML', exc) from None
    if not isinstance(value, dict):
        raise OpsError(f'{path} must hold a YAML mapping.', INPUT)
    return value


def prepare_materials(materials: dict) -> None:
    for attempt, items in materials.items():
        for item in items:
            relative = PurePosixPath(attempt, item['file'])
            try:
                item['content'] = authored_material_content(item['content'], item['metadata'], relative)
            except ValueError as exc:
                raise _material_error(exc) from None


def _material_error(exc: ValueError) -> OpsError:
    codes = {'document_presentation_unsupported', 'document_block_unsupported'}
    api = {'error_code': str(exc)} if str(exc) in codes else None
    return OpsError(str(exc).splitlines()[0], INPUT, api=api)


def read_folder(root: Path, *, verbatim: bool = False) -> dict:
    """Read for authoring, or verbatim to compare against a stored digest."""
    scoring_folder.plain(root, root.parent.resolve())
    manifest = _yaml(root / MANIFEST, required=True)
    materials_dir, publish_name = _layout(manifest)
    publish = _yaml(root / publish_name, required=False)
    try:
        materials = scenario_material_files.load_material_groups(
            root / materials_dir, include_file=True, verbatim=verbatim,
        )
    except ValueError as exc:
        if isinstance(exc.__cause__, yaml.YAMLError):
            # scenario_material_files appends the parser text to the file name.
            raise _yaml_error(str(exc).removesuffix(f': {exc.__cause__}'), exc.__cause__) from None
        raise _material_error(exc) from None
    bundle = {'manifest': manifest, 'publish': publish, 'materials': materials}
    scoring = scoring_folder.read(root, _yaml, (materials_dir, publish_name))
    if scoring is not None:
        bundle['scoring'] = scoring
    try:
        return json.loads(json.dumps(bundle, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise OpsError(f'{root} holds a value that JSON cannot carry: {exc}.', INPUT,
                       'Quote dates and other special values in the YAML.') from None
