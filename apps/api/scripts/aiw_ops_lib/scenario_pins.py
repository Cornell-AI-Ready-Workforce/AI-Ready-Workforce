"""Recompute the local scoring pins and prove the proposed unit before writing it."""

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

import yaml
from aiw_scoring.engine_api import RubricError, compile_unit, effective_sha256, read_json
from aiw_scoring.rubric import package_pin
from pydantic import ValidationError

from aiw_ops_lib import scoring_folder
from aiw_ops_lib.core import INPUT, OpsError
from aiw_ops_lib.scenario_folder import MANIFEST, _layout, _yaml
from app.schemas.scoring_units import ScoringUnit
from app.services import scoring_unit_checks
from scripts.library_engine_upgrade import repin_manifest, scalar_edit


def _document(files: dict, name: str, role: str) -> dict:
    try:
        data = read_json(files[name])
    except KeyError:
        raise OpsError(f'{role}_file_missing: scoring/{name}', INPUT) from None
    except RubricError:
        raise OpsError(f'{role}_json_invalid: scoring/{name}', INPUT) from None
    if not isinstance(data, dict):
        raise OpsError(f'{role}_object_required: scoring/{name}', INPUT)
    return data


def _compile(unit: ScoringUnit):
    files = {key: text for key, text in unit.files.items() if key != unit.wording}
    binding = _document(files, unit.binding, 'binding')
    try:
        reference = binding['overlay']
        installed = package_pin(reference)
        changed = False
        if installed is None:
            overlay = _document(files, reference['file'], 'overlay')
            overlay_sha = hashlib.sha256(files[reference['file']].encode()).hexdigest()
            changed = reference.get('sha256') != overlay_sha
            reference['sha256'] = overlay_sha
        else:
            overlay = read_json(installed)
        for row in binding['facts']:
            approved = row['approved']
            name = approved['file']
            facts = _document(files, name, 'facts')
            if type(row['task']) not in (int, str):
                raise TypeError
            task = str(row['task'])
            if installed is None and not isinstance(overlay.get(task), dict):
                raise OpsError(f'overlay_task_missing: scoring/{reference["file"]}: needs an object for task {task}', INPUT)
            # The binding fills missing fields from the overlay. An approved field takes precedence.
            effective = effective_sha256({**overlay[task], **facts})
            sha = hashlib.sha256(files[name].encode()).hexdigest()
            if (approved.get('sha256'), row.get('effective_sha256')) != (sha, effective):
                approved['sha256'], row['effective_sha256'] = sha, effective
                changed = True
    except RubricError as exc:
        raise OpsError(f'Scoring unit refused: {exc.code}: {exc.location or f"scoring/{unit.binding}"}', INPUT) from None
    except (KeyError, TypeError, AttributeError):
        raise OpsError(f'binding_schema_invalid: scoring/{unit.binding}: check the facts and overlay references.',
                       INPUT) from None
    if changed:
        files[unit.binding] = json.dumps(binding, ensure_ascii=False, indent=2) + '\n'
    # The engine does not always say which file it refused.
    inputs = ', '.join(f'scoring/{name}' for name in (
        unit.rubric, unit.binding, *(row['approved']['file'] for row in binding['facts'])))
    try:
        resolved = compile_unit(files, unit.rubric, unit.binding, unit.dimensions)
    except RubricError as exc:
        location = exc.location or f'check {inputs}'
        raise OpsError(f'Scoring unit refused: {exc.code}: {location}', INPUT) from None
    except (TypeError, AttributeError):
        # The engine traverses nested facts before it validates every list and mapping.
        raise OpsError(f'Scoring unit refused: invalid structure: check {inputs}', INPUT) from None
    return resolved, files[unit.binding].encode()


def _label(raw: bytes, label: str) -> bytes:
    text = raw.decode()
    tree = yaml.compose(text)
    node = next(value for key, value in tree.value if key.value == 'version_label')
    if node.value == label:
        return raw
    start, end, value = scalar_edit(text, node, label)
    updated = text[:start] + value + text[end:]
    if yaml.safe_load(updated)['version_label'] != label:
        raise OpsError('scoring/unit.yaml: invalid version_label', INPUT)
    return updated.encode()


def _write(changes: dict[Path, bytes]) -> None:
    originals = {}
    installed = []
    staged = {}
    try:
        for path, data in changes.items():
            # A read-only target can be replaced but cannot be restored in place.
            for destinations, content in ((originals, path.read_bytes()), (staged, data)):
                with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
                    destinations[path] = Path(handle.name)
                    handle.write(content)
                shutil.copymode(path, destinations[path])
        for path, temporary in staged.items():
            os.replace(temporary, path)
            installed.append(path)
    except OSError:
        for path in reversed(installed):
            os.replace(originals[path], path)
        raise
    finally:
        for temporary in (*originals.values(), *staged.values()):
            temporary.unlink(missing_ok=True)


def pin(root: Path, label: str | None) -> dict:
    manifest = root / MANIFEST
    scoring = root / scoring_folder.FOLDER
    metadata = scoring / scoring_folder.UNIT
    scoring_folder.plain(root, root.parent.resolve())
    try:
        data = _yaml(manifest, required=True)
        source = scoring_folder.read(root, _yaml, _layout(data))
        if source is None:
            raise OpsError('scoring_unit_required', INPUT)
        try:
            unit = ScoringUnit.model_validate(source)
            version = scoring_unit_checks.LABEL.validate_python(unit.version_label if label is None else label)
        except ValidationError as exc:
            field = '.'.join(map(str, exc.errors()[0]['loc'])) or 'version_label'
            raise OpsError(f'scoring/unit.yaml: invalid {field}', INPUT) from None
        resolved, binding = _compile(unit)
        proposed_unit = unit.model_copy(update={'version_label': version,
                                               'files': {**unit.files, unit.binding: binding.decode()}})
        try:
            scoring_unit_checks._compiled(proposed_unit, resolved)
        except scoring_unit_checks.ScoringUnitError as exc:
            raise OpsError(str(exc), INPUT) from None
        raw = manifest.read_bytes()
        try:
            updated = repin_manifest(raw, resolved)
        except (StopIteration, TypeError, ValueError):
            raise OpsError('manifest.yaml: invalid flow_config.scoring_binding', INPUT) from None
        proposed = {scoring / unit.binding: binding, manifest: updated}
        if label is not None:
            proposed[metadata] = _label(metadata.read_bytes(), version)
        changes = {path: value for path, value in proposed.items() if path.read_bytes() != value}
        _write(changes)
    except yaml.YAMLError:
        raise OpsError('Cannot pin: invalid rendered YAML.', INPUT) from None
    except OSError as exc:
        raise OpsError(f'Cannot pin {root}: {exc.strerror}', INPUT) from None
    return {'version_label': version, 'changed': [str(path.relative_to(root)) for path in changes],
            'binding_sha256': resolved.binding_sha256, 'facts_sha256': resolved.facts_sha256}
