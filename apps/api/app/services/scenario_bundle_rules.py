"""Canonical form, change list and the managed marker of scenario bundles."""
import hashlib
import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select

from app.db.router import get_session_for_current_tenant
from app.models.instruments import CaseSpecModel, TaskFamilyModel

BUNDLE_MARKER = 'scenario_bundle'
_MISSING = object()


def bundle_error(code: str, detail: Any, status: int = 422) -> HTTPException:
    return HTTPException(status, {'error_code': code, 'detail': detail})


def _strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def canonical_bytes(value: Any) -> bytes:
    """Object keys sorted, arrays kept in submitted order, compact UTF-8 JSON."""
    # PostgreSQL text cannot hold NUL; refuse it here instead of failing at the write.
    if any('\x00' in text for text in _strings(value)):
        raise bundle_error('bundle_invalid', 'Bundle text must not contain NUL characters.')
    try:
        return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                          allow_nan=False).encode('utf-8')
    except UnicodeEncodeError:
        raise bundle_error('bundle_invalid', 'Bundle text must be valid UTF-8 (no lone surrogate code points).') from None
    except ValueError:
        raise bundle_error('bundle_invalid', 'Bundle numbers must be finite (no NaN or Infinity).') from None


def digest(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def _same(left: Any, right: Any) -> bool:
    if left is _MISSING or right is _MISSING:
        return left is right
    return canonical_bytes(left) == canonical_bytes(right)


def _compare(changes: list[dict[str, str]], section: str, path: str, before: Any, after: Any) -> None:
    if _same(before, after):
        return
    change = 'added' if before is _MISSING else 'removed' if after is _MISSING else 'changed'
    changes.append({'section': section, 'path': path, 'change': change})


def _scoring_files(unit: dict[str, Any] | None) -> dict[str, Any]:
    """The unit as its aiw_ops folder holds it: unit.yaml, then each file by its path under scoring/."""
    if unit is None:
        return {}
    return {'unit.yaml': {key: value for key, value in unit.items() if key != 'files'}, **unit['files']}


def bundle_diff(old: dict[str, Any], new: dict[str, Any]) -> list[dict[str, str]]:
    """Name each changed manifest key, publish key, material and scoring file; never include content."""
    changes: list[dict[str, str]] = []
    for key in sorted(old['manifest'].keys() | new['manifest'].keys()):
        _compare(changes, 'manifest', key, old['manifest'].get(key, _MISSING), new['manifest'].get(key, _MISSING))
    old_publish, new_publish = old['publish'], new['publish']
    if old_publish is None or new_publish is None:
        if old_publish is not new_publish:
            changes.append({'section': 'publish', 'path': '', 'change': 'added' if old_publish is None else 'removed'})
    else:
        for key in sorted(old_publish.keys() | new_publish.keys()):
            _compare(changes, 'publish', key, old_publish.get(key, _MISSING), new_publish.get(key, _MISSING))
    for attempt in sorted(old['materials'].keys() | new['materials'].keys()):
        before = {item['id']: item for item in old['materials'].get(attempt, [])}
        after = {item['id']: item for item in new['materials'].get(attempt, [])}
        for material_id in sorted(before.keys() | after.keys()):
            _compare(changes, 'materials', f'{attempt}/{material_id}',
                     before.get(material_id, _MISSING), after.get(material_id, _MISSING))
        if [key for key in before if key in after] != [key for key in after if key in before]:
            changes.append({'section': 'materials', 'path': attempt, 'change': 'reordered'})
    old_scoring, new_scoring = _scoring_files(old.get('scoring')), _scoring_files(new.get('scoring'))
    for path in sorted(old_scoring.keys() | new_scoring.keys()):
        _compare(changes, 'scoring', path, old_scoring.get(path, _MISSING), new_scoring.get(path, _MISSING))
    return changes


def bundle_marker(tenant_id: str, version: int, bundle_digest: str) -> dict[str, Any]:
    return {'tenant_id': tenant_id, 'version': version, 'digest': bundle_digest}


def reject_bundle_managed(generation_diagnostics: dict[str, Any] | None, tenant_id: str) -> None:
    """Bundle-managed library families change only through push and revert.

    Import writes the marker with the family's first row and it never changes
    tenant, so this check needs no lock. Assigned copies carry the library
    tenant in the marker and stay outside this rule.
    """
    marker = (generation_diagnostics or {}).get(BUNDLE_MARKER)
    if isinstance(marker, dict) and marker.get('tenant_id') == tenant_id:
        raise bundle_error('scenario_bundle_managed',
                           'This scenario is managed by scenario bundles; push a new revision instead.', 409)


def reject_bundle_managed_case(tenant_id: str, *, case_id: Any = None, context_pack_id: Any = None) -> None:
    """Refuse edits to a case, or to the context pack behind a case, that a bundle-managed family uses.

    Import writes the family, its case and its context pack with the marker in one
    transaction, and push keeps both ids, so this check needs no lock either.
    """
    query = select(TaskFamilyModel.generation_diagnostics).where(TaskFamilyModel.tenant_id == tenant_id)
    if case_id is not None:
        query = query.where(TaskFamilyModel.case_id == str(case_id))
    else:
        query = query.join(CaseSpecModel, (CaseSpecModel.tenant_id == TaskFamilyModel.tenant_id)
                           & (CaseSpecModel.id == TaskFamilyModel.case_id)).where(
                               CaseSpecModel.context_pack_id == str(context_pack_id))
    with get_session_for_current_tenant() as db:
        for diagnostics in db.scalars(query):
            reject_bundle_managed(diagnostics, tenant_id)
