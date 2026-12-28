"""Build a local bundle. Only the final rename exposes it to the operator."""

import ctypes
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from aiw_ops_lib import scenario_check, scenario_content, scenario_edits, scenario_pins, scoring_folder
from aiw_ops_lib.core import INPUT, OpsError
from aiw_ops_lib.scenario_bundles import _dump
from aiw_ops_lib.scenario_folder import MANIFEST, STATE, _layout, _yaml, read_folder
from app.services.fluency_framework import FRAMEWORK_SCORED_KEYS


# Stored rubric text for a scenario whose scores all come from its scoring unit, based on the wording
# of the live practice scenarios, with the task name taken out. Order: anchor, evaluation point, common
# failure, lowest level, highest level.
_RUBRIC_TEXT = {
    'delegation': ('Gives the AI bounded parts of the work and keeps the decisions.',
                   'Assigns named outputs or steps to the AI.',
                   'Hands the whole task to the AI without review.',
                   'No bounded request to the AI.',
                   'Requests are bounded and every AI change is reviewed.'),
    'description': ('Gives the AI the readers, sources, limits and form of the work.',
                    'Names the files and what to take from each.',
                    'Asks for generic work without the readers, the files or the limits.',
                    'Requests lack context.',
                    'Requests set the readers, sources, limits and form.'),
    'discernment': ("Checks the AI's output against the source files.",
                    'Checks facts, numbers and limits against the files.',
                    'Accepts an AI answer without a source check.',
                    'No AI claim is checked.',
                    'Consequential AI claims are checked against the sources.'),
    'diligence': ('Reviews the final work before submission.',
                  'Opens and edits the final work.',
                  'Submits AI output unread.',
                  'The final work is not reviewed.',
                  'The deliverable is reviewed and corrected.'),
    'deliver': ('Submits work that matches the source files and the task brief.',
                'Content and wording match the files.',
                'The work conflicts with a source file.',
                'The work conflicts with the sources.',
                'The work matches the sources.'),
}
# The governance text of the library scenarios, word for word.
_INTEGRITY_POLICY = (
    'AI assistance is required and measured, not policed: the embedded assistant is the sanctioned '
    'channel and scoring uses only in-platform evidence. Time-expired sessions freeze to a submitted '
    'state; consent and AI-use policy text is verbatim-immutable. No accommodation-specific integrity '
    'exceptions exist in this pilot.'
)
_RETENTION_POLICY = (
    "Raw candidate content follows the platform's 1095-day retention default with "
    'purgeable-content/retained-telemetry separation and the deployed retention floor; scoring and '
    'audit event logs form the retained, hash-chained audit record. No raw candidate PII is logged; '
    'Connect IDs are pseudonymous.'
)


def _rubric() -> dict:
    # The importer requires these five dimensions even when the unit supplies all scores.
    dimensions = []
    for key in FRAMEWORK_SCORED_KEYS:
        anchor, point, failure, low, high = _RUBRIC_TEXT[key]
        dimensions.append({
            'key': key, 'anchor': anchor, 'evaluation_points': [point],
            'evidence_signals': ['materials_viewed'], 'common_failure_modes': [failure],
            'score_bands': {'1': low, '5': high},
        })
    return {'dimensions': dimensions, 'failure_modes': ['Submits AI output that conflicts with the sources.']}


def _publish(minutes: int) -> dict:
    return {'governance_policy': {
        'ai_mode': 'required', 'modality': 'written', 'human_review_threshold': 1.0,
        'candidate_feedback_visibility': 'full', 'duration_minutes': minutes,
        'integrity_ai_accommodation_policy': _INTEGRITY_POLICY,
        'retention_audit_policy': _RETENTION_POLICY,
    }}


def _prepare(root: Path, source: Path) -> list[dict]:
    path = root / MANIFEST
    manifest = _yaml(path, required=True)
    materials, publish = _layout(manifest)
    if any(name.casefold() in ('look.yaml', 'edits.json') for name in (materials, publish)):
        raise OpsError('manifest.yaml: look.yaml and edits.json are reserved build inputs', INPUT)
    pulled = (root / STATE).is_file()
    flow = manifest.get('flow_config')
    authored = manifest.get('authored_content')
    if not isinstance(flow, dict) or not isinstance(authored, dict):
        raise OpsError('manifest.yaml needs flow_config and authored_content mappings', INPUT)
    changed = False
    if 'rubric' not in authored:
        authored['rubric'] = _rubric()
        changed = True
    binding = flow.setdefault('scoring_binding', {})
    if not isinstance(binding, dict):
        raise OpsError('manifest.yaml needs a scoring_binding mapping', INPUT)
    for name in ('id', 'binding_sha256', 'facts_sha256'):
        if name not in binding:
            # The pin command replaces the three scalars without rewriting other YAML.
            binding[name] = ''
            changed = True
    look = root / 'look.yaml'
    if look.is_file():
        flow['look'] = _yaml(look, required=True)
        look.unlink()
        changed = True
    if changed:
        path.write_text(_dump(manifest))
    if not pulled and not (root / publish).exists():
        constraints = manifest.get('constraints')
        if not isinstance(constraints, dict) or type(constraints.get('timebox_minutes')) is not int:
            raise OpsError('manifest.yaml needs constraints.timebox_minutes to generate publish text', INPUT)
        (root / publish).write_text(_dump(_publish(constraints['timebox_minutes'])))
    groups = read_folder(root, verbatim=True)['materials']
    warnings = scenario_content.convert(root / materials, source / materials, groups, pulled=pulled)
    known = {MANIFEST, STATE, materials, publish, scoring_folder.FOLDER}
    for entry in sorted(root.iterdir()):
        if entry.name not in known:
            warnings.append({'rule': 'unknown_file', 'path': entry.name,
                             'detail': 'Copied an unrecognized top-level entry without processing it.'})
    scenario_pins.pin(root, None)
    return warnings


def _require_new(out: Path) -> None:
    if out.exists() or out.is_symlink():
        raise OpsError(f'build_output_exists: {out}', INPUT)


def _publish_folder(root: Path, out: Path) -> None:
    # POSIX rename can replace an empty directory created after the last check.
    _require_new(out)
    library = ctypes.CDLL(None, use_errno=True)
    if sys.platform == 'darwin':
        rename_excl = 0x00000004
        result = library.renamex_np(os.fsencode(root), os.fsencode(out), rename_excl)
    elif sys.platform == 'linux':
        at_fdcwd, rename_noreplace = -100, 1
        result = library.renameat2(at_fdcwd, os.fsencode(root), at_fdcwd, os.fsencode(out), rename_noreplace)
    else:
        raise OpsError('Exclusive directory rename requires macOS or Linux.', INPUT)
    if result:
        error = ctypes.get_errno()
        _require_new(out)
        raise OSError(error, os.strerror(error), out)


def _report(source: Path, root: Path, out: Path, edits: list, warnings: list) -> dict:
    checked = scenario_check.check(SimpleNamespace(dir=root))
    changed = []
    for path in sorted(root.rglob('*')):
        name = path.relative_to(root)
        original = source / name
        if path.is_file() and (not original.exists() or path.read_bytes() != original.read_bytes()):
            changed.append(str(name))
    counts = {'tool': 0, 'decision': 0}
    for entry in edits:
        counts[entry['cause']] += 1
    return {'ok': checked['ok'], 'dir': str(out), 'digest': checked['digest'], 'status': checked['status'],
            'edits_by_cause': counts, 'edits that are not decisions': counts['tool'], 'edits': edits,
            'changed': changed, 'warnings': checked['warnings'] + warnings}


def printed(report: dict) -> str:
    # The generic table renderer truncates long lists, including files that an edit touched.
    counts = report['edits_by_cause']
    lines = [f"Bundle {report['digest']}  {report['status']}  {report['dir']}",
             f"Edits  decision {counts['decision']}  tool {counts['tool']}",
             f"edits that are not decisions  {report['edits that are not decisions']}"]
    for entry in report['edits']:
        lines.extend(f"Edit {entry['number']}  {entry['cause']}  {name}" for name in entry['files'])
    lines.extend(f"Changed  {name}" for name in report['changed'])
    lines.extend(f"Warning  {item['rule']}  {item['path']}  {item['detail']}" for item in report['warnings'])
    return '\n'.join(lines)


def _stage(source: Path, root: Path, out: Path) -> dict:
    try:
        shutil.copytree(source, root, symlinks=True)
        edits, warnings = scenario_edits.apply(root)
        warnings.extend(_prepare(root, source))
        result = _report(source, root, out, edits, warnings)
        _publish_folder(root, out)
        return result
    except OpsError as exc:
        raise OpsError(str(exc).replace(str(root), str(source)), exc.code, exc.remediation,
                       exc.status, exc.api) from None
    except shutil.Error as exc:
        name, _, reason = exc.args[0][0]
        raise OpsError(f'Cannot copy {name}: {reason}'.replace(str(root), str(source)), INPUT) from None
    except (OSError, ValueError) as exc:
        raise OpsError(f'Cannot build {out}: {exc}'.replace(str(root), str(source)), INPUT) from None


def build(source: Path, out: Path) -> dict:
    source, out = source.absolute(), out.absolute()
    try:
        _require_new(out)
        scoring_folder.plain(source, source.parent.resolve())
        if not source.is_dir():
            raise OpsError(f'build_source_missing: {source}', INPUT)
        if any(parent.exists() and os.path.samefile(parent, source) for parent in out.resolve().parents):
            raise OpsError('build_output_inside_source', INPUT)
        inside = source.resolve()
        for entry in source.rglob('*'):
            scoring_folder.plain(entry, inside)
            if not entry.is_dir() and not entry.is_file():
                raise OpsError(f'Expected a regular file: {entry}', INPUT)
        with tempfile.TemporaryDirectory(dir=out.parent, prefix='.aiw-build-') as temporary:
            return _stage(source, Path(temporary) / 'bundle', out)
    except (OSError, ValueError) as exc:
        raise OpsError(f'Cannot build {out}: {exc}', INPUT) from None
