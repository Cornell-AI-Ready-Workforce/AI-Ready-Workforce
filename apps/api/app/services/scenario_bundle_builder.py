"""Build a library family's runtime content from a submitted scenario bundle, without database access."""
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from pydantic import BaseModel, ValidationError

from app.content.material_conversion import converted_mode
from app.core.security import UserContext
from app.repositories.family_content import FamilyContent
from app.schemas.cases import CaseSpec, Rubric
from app.schemas.intake import BusinessContextPack
from app.schemas.score_protocols import SCORING_UNIT_REQUIRED
from app.schemas.scoring_units import ScoringUnit
from app.schemas.source_packs import SourcePack, SourcePackMaterial
from app.schemas.task_families import (TaskFamily, TaskFamilyAttemptConfig,
    TaskFamilyFlowConfig, TaskFamilyPublishRequest)
from app.services.case_blueprints import validate_case_blueprint
from app.services.deliverable_roles import check_deliverable_roles
from app.services.family_content_checks import (check_instrument, reuse_variant_ids, source_pack_approval_failure,
    source_pack_lineage_diagnostics)
from app.services.family_publication import validated_publication
from app.services.generation import generate_from_authored_case
from app.services.generator_intake import _build_source_pack, build_intake_case
from app.services.scenario_bundle_rules import BUNDLE_MARKER, bundle_error, bundle_marker
from app.services.scenario_manifest import build_intake_payload, check_material_hint_names, validate_manifest_mapping
from app.services.scenario_materials import authored_material_content, validate_material_metadata
from app.services.scenario_material_profiles import check_authored_material_profile
from app.services.scoring_unit_checks import ScoringUnitError, check_scoring_unit
from app.services.source_packs import AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN

_PUBLISH_KEYS = {'approver_note', 'validity_review', 'governance_policy'}


@dataclass
class BuiltScenario:
    context_pack: BusinessContextPack
    case: CaseSpec
    packs: dict[UUID, SourcePack]
    rubric: Rubric
    rubric_payload: dict[str, Any]
    family: TaskFamily

    @property
    def published(self) -> bool:
        return self.family.status == 'published'


def _refuse_unknown_keys(value: Any, model: type[BaseModel], label: str) -> None:
    # The shared models ignore unknown keys so that stored families stay readable; a bundle must not carry any.
    unknown = sorted(set(value) - model.model_fields.keys()) if isinstance(value, dict) else []
    if unknown:
        raise ValueError(f'{label} has unknown keys: {", ".join(unknown)}; '
                         f'known keys: {", ".join(sorted(model.model_fields))}')


def _flow(manifest: dict[str, Any], *, refuse_unknown_keys: bool) -> TaskFamilyFlowConfig:
    flow_config = manifest.get('flow_config')
    raw_attempts = flow_config.get('attempts') if isinstance(flow_config, dict) else None
    for raw in raw_attempts if isinstance(raw_attempts, list) else []:
        if isinstance(raw, dict) and raw.get('rubric_behavior') == 'swapped':
            raise bundle_error('swapped_rubric_unsupported',
                               f"Scenario bundles do not support swapped rubrics yet: {raw.get('key')}")
    flow = validate_manifest_mapping(manifest, stored_flow=not refuse_unknown_keys)
    if manifest.get('generation_mode') != 'authored':
        raise ValueError('Scenario bundles require manifest generation_mode: authored')
    if refuse_unknown_keys:
        _refuse_unknown_keys(manifest['flow_config'], TaskFamilyFlowConfig, 'flow_config')
        for index, raw in enumerate(raw_attempts if isinstance(raw_attempts, list) else []):
            _refuse_unknown_keys(raw, TaskFamilyAttemptConfig, f'flow_config attempts[{index}]')
    for attempt in flow.attempts:
        if attempt.task_variant_id or attempt.source_pack_id or attempt.rubric_id:
            raise ValueError('flow_config attempts must not set task_variant_id, source_pack_id or rubric_id; '
                             f'the server assigns them: {attempt.key}')
    return flow


_METADATA_SUFFIX = '.metadata.yaml'


def _check_file(file: str, label: str) -> None:
    """``file`` is the material's path under its attempt folder, as scenario_material_files reads it."""
    if not file:
        raise ValueError(f'material file must not be empty: {label}')
    if file.startswith('/'):
        raise ValueError(f'material file must be relative to the attempt folder: {label}')
    if '\\' in file:
        raise ValueError(f'material file must use "/" separators, not "\\": {label}')
    if any(part in ('', '.', '..') for part in file.split('/')):
        raise ValueError(f'material file must not have empty, "." or ".." parts: {label}')
    # scenario_material_files skips hidden files such as .DS_Store, so a pull could not read this material back.
    if any(part.startswith('.') for part in file.split('/')):
        raise ValueError(f'material file must not have a part that starts with ".": {label}')
    if file.endswith(_METADATA_SUFFIX):
        raise ValueError(f'material file must not end with .metadata.yaml: {label}')
    # APFS and ext4 hold at most 255 UTF-8 bytes per name, and a pull also writes the sidecar.
    parts = file.split('/')
    if any(len(part.encode('utf-8')) > 255 for part in [*parts[:-1], parts[-1] + _METADATA_SUFFIX]):
        raise ValueError(f'material file parts must be at most 255 UTF-8 bytes, counting .metadata.yaml '
                         f'on the file name: {label}')


def _path_key(path: str) -> tuple[str, ...]:
    return tuple(unicodedata.normalize('NFC', part).casefold() for part in path.split('/'))


def _claim_paths(file: str, folders: dict[tuple[str, ...], str], written: dict[tuple[str, ...], str],
                 label: str) -> None:
    """Refuse paths that a pull cannot write side by side and read back unchanged.

    macOS file systems ignore case and Unicode normalization, so paths with one key name one
    file or folder. A pull writes each content file, its sidecar and every parent folder.
    """
    parts = file.split('/')
    for end in range(1, len(parts)):
        folder = '/'.join(parts[:end])
        key = _path_key(folder)
        if key in written:
            raise ValueError(f'material file {file} needs folder {folder}, but {written[key]} is a file: {label}')
        if folders.setdefault(key, folder) != folder:
            raise ValueError(f'material folder {folder} is also spelled {folders[key]}; use one spelling: {label}')
    for path in (file, file + _METADATA_SUFFIX):
        key = _path_key(path)
        if key in folders:
            raise ValueError(f'material file {path} is a folder of another material file: {label}')
        if key in written:
            raise ValueError(f'material file {path} collides with {written[key]} '
                             f'(same name ignoring case and Unicode form): {label}')
        written[key] = path


def _materials(bundle: dict[str, Any], keys: list[str], *, authoring: bool) -> tuple[dict[str, list[SourcePackMaterial]], dict[str, set[str]]]:
    supplied = bundle['materials']
    if set(supplied) != set(keys):
        raise ValueError('materials attempt keys must exactly match the family flow: '
                         f'expected={sorted(keys)} supplied={sorted(supplied)}')
    groups: dict[str, list[SourcePackMaterial]] = {}
    for key in keys:
        if not supplied[key]:
            raise ValueError(f'materials/{key} must include at least one material')
        groups[key] = []
        files: list[str] = []
        folders: dict[tuple[str, ...], str] = {}
        written: dict[tuple[str, ...], str] = {}
        for item in supplied[key]:
            label = f"materials/{key}/{item['id']}"
            if any(material.id == item['id'] for material in groups[key]):
                raise ValueError(f"duplicate material id for {key}: {item['id']}")
            _check_file(item['file'], label)
            _claim_paths(item['file'], folders, written, label)
            # load_material_groups reads files in this order, so a pull reads back the stored order.
            if files and PurePosixPath(item['file']).parts < PurePosixPath(files[-1]).parts:
                raise ValueError(f"materials/{key} must be in file path order: {item['file']} comes after {files[-1]}: {label}")
            files.append(item['file'])
            if 'id' in item['metadata']:
                raise ValueError(f'material metadata must not include id; the material id names it: {label}')
            metadata = validate_material_metadata({**item['metadata'], 'id': item['id']}, label)
            if item['title'] != str(metadata['path']).strip():
                raise ValueError(f'material title must equal metadata path: {label}')
            if authoring:
                check_authored_material_profile(item['content'], metadata, label)
            groups[key].append(SourcePackMaterial(id=item['id'], title=item['title'],
                content=authored_material_content(item['content'], metadata, f"materials/{key}/{item['file']}",
                                                  stored=not authoring),
                metadata=item['metadata']))
    # Manifest hints name files; a title can be a display name such as "sources/Dana's email".
    names = {key: {PurePosixPath(item['file']).name.lower() for item in supplied[key]} for key in keys}
    return groups, names


def _scoring_unit(raw: Any, flow: TaskFamilyFlowConfig, groups: dict[str, list[SourcePackMaterial]]) -> ScoringUnit:
    # The server validated the shape of a submitted bundle; a stored revision or an offline folder is checked here.
    if raw is None:
        raise ScoringUnitError(SCORING_UNIT_REQUIRED)
    try:
        unit = ScoringUnit.model_validate(raw)
    except ValidationError as exc:
        error = exc.errors()[0]
        raise ScoringUnitError(f"scoring_section_invalid:{'.'.join(map(str, error['loc']))}: {error['msg']}") from None
    check_scoring_unit(unit, flow, groups)
    return unit


def build_scenario_content(bundle: dict[str, Any], *, user: UserContext, version: int, bundle_digest: str,
                           refuse_unknown_flow_keys: bool, existing: FamilyContent | None = None,
                           existing_context: BusinessContextPack | None = None) -> BuiltScenario:
    """Return validated content; any authoring error becomes a 422 with the checker's message.
    A scoring unit refusal keeps its own code (scoring_unit_checks).

    refuse_unknown_flow_keys is False only for a stored revision: it uses the stored-read flow model,
    including the retired look alias, and may hold ignored keys. New profile authoring rules also
    apply only to new bundles; stored reads and reverts retain their HTML contract.
    """
    try:
        return _build(bundle, user=user, version=version, bundle_digest=bundle_digest,
                      refuse_unknown_flow_keys=refuse_unknown_flow_keys, existing=existing,
                      existing_context=existing_context)
    except ScoringUnitError as exc:
        raise bundle_error(exc.code, str(exc)) from None
    except ValueError as exc:
        code = str(exc) if str(exc) in {'document_presentation_unsupported', 'document_block_unsupported'} else 'bundle_invalid'
        raise bundle_error(code, str(exc)) from None


def _build(bundle, *, user, version, bundle_digest, refuse_unknown_flow_keys, existing, existing_context) -> BuiltScenario:
    manifest, publish = bundle['manifest'], bundle['publish']
    flow = _flow(manifest, refuse_unknown_keys=refuse_unknown_flow_keys)
    keys = [attempt.key for attempt in flow.attempts]
    groups, names = _materials(bundle, keys, authoring=refuse_unknown_flow_keys)
    if flow.material_formats == 'html_v1':
        # A bundle stores its materials as submitted; it does not convert them to the HTML formats.
        for key in keys:
            for material in groups[key]:
                if converted_mode(material.id, material.metadata) is not None:
                    raise ValueError('material_formats html_v1 requires HTML materials; convert the material or set '
                                     f'material_formats: as_authored: materials/{key}/{material.id}')
    check_material_hint_names(manifest, names)
    # Before the unit check, whose refusal names no authored slot (L535).
    check_deliverable_roles(flow.deliverable_roles, groups)
    unit = _scoring_unit(bundle.get('scoring'), flow, groups)
    request = None
    if publish is not None:
        unknown = sorted(set(publish) - _PUBLISH_KEYS)
        if unknown:
            raise ValueError('publish has unknown keys: ' + ', '.join(unknown))
        request = TaskFamilyPublishRequest.model_validate(publish)
    now = datetime.now(timezone.utc)
    tenant_id, actor = user.tenant_id, user.user_id
    context = BusinessContextPack(tenant_id=tenant_id, **build_intake_payload(manifest))
    if existing_context is not None:
        context = context.model_copy(update={'id': existing_context.id, 'status': existing_context.status,
                                             'created_at': existing_context.created_at})
    previous_packs: dict[str, SourcePack] = {}
    for attempt in existing.family.flow_config.attempts if existing else []:
        previous = existing.packs.get(attempt.source_pack_id) if attempt.source_pack_id else None
        if previous is not None:
            previous_packs[attempt.key] = previous
    pack_ids = {key: previous_packs[key].id if key in previous_packs else uuid4() for key in keys}
    case = build_intake_case(context, source_pack_id=pack_ids[keys[0]])
    if existing is not None:
        case = case.model_copy(update={'id': existing.case.id, 'created_at': existing.case.created_at})
    case = validate_case_blueprint(case)
    packs: dict[UUID, SourcePack] = {}
    for attempt in flow.attempts:
        scaffold = _build_source_pack(context, user, pack_variant=attempt.pack_variant,
                                      source_pack_origin=AUTHORED_MANIFEST_SOURCE_PACK_ORIGIN)
        previous = previous_packs.get(attempt.key)
        pack = scaffold.model_copy(update={
            'id': pack_ids[attempt.key], 'materials': groups[attempt.key],
            'created_at': previous.created_at if previous else now, 'updated_at': now,
            'status': 'approved' if request else 'draft', 'review_note': request.approver_note if request else None,
            'approved_by': actor if request else None, 'approved_at': now if request else None,
        })
        failure = source_pack_approval_failure(pack)
        if failure:
            raise ValueError(f'{failure}: {attempt.key}')
        packs[pack.id] = pack
    generated = generate_from_authored_case(case, authored_content=manifest['authored_content'], attempt_keys=keys,
                                            variant_count=manifest['variant_intent']['variant_count'])
    variants, attempt_variant_ids = reuse_variant_ids(existing.family.variants if existing else [], generated.task_family)
    rubric = generated.rubric.model_copy(update={'id': existing.family.rubric_id}) if existing else generated.rubric
    rubric_payload = {**rubric.model_dump(mode='json'), 'owner_tenant_id': tenant_id}
    attempts = [attempt.model_copy(update={'task_variant_id': UUID(attempt_variant_ids[attempt.key][0]),
                'source_pack_id': pack_ids[attempt.key], 'rubric_id': rubric.id}) for attempt in flow.attempts]
    # Diagnostics come from this build only; nothing carries over from earlier revisions.
    diagnostics = {
        **generated.task_family.generation_diagnostics,
        'authored_attempt_variant_ids': attempt_variant_ids,
        'generation_mode': 'authored', 'assessment_format': case.assessment_format, 'generated_by': actor,
        'context_pack_id': str(context.id),
        **source_pack_lineage_diagnostics(packs[pack_ids[keys[0]]]),
        'source_pack_ids': [str(pack_ids[key]) for key in keys], 'generated_attempt_count': len(attempts),
        BUNDLE_MARKER: bundle_marker(tenant_id, version, bundle_digest),
    }
    if case.simulator_template_id and case.simulator_template_id.strip():
        diagnostics['template_id'] = case.simulator_template_id.strip()
    if request is not None:
        diagnostics.update({'review_decision': 'approve', 'review_note': request.approver_note,
                            'reviewed_by': actor, 'reviewed_at': now.isoformat()})
    family = generated.task_family.model_copy(update={
        'id': existing.family.id if existing else generated.task_family.id, 'case_id': case.id,
        'variants': variants, 'rubric_id': rubric.id, 'rubric': rubric, 'status': 'generated',
        'template_lifecycle_status': 'draft', 'version': version, 'activated_at': now,
        'generation_diagnostics': diagnostics, 'flow_config': flow.model_copy(update={'attempts': attempts}),
        'scoring_unit': unit,
    })
    rubrics = {rubric.id: rubric_payload}
    if request is not None:
        try:
            family = validated_publication(family, case, request, content=FamilyContent(family, case, packs, rubrics))
        except HTTPException as exc:
            raise bundle_error('publication_invalid', exc.detail) from None
    check_instrument(family, tenant_id=tenant_id, content=FamilyContent(family, case, packs, rubrics))
    return BuiltScenario(context, case, packs, rubric, rubric_payload, family)
