"""The scoring unit checks of bundle push and import, the offline check and activation (L535, L537, L539).

check_scoring_unit(unit, flow_config, materials) compiles the unit with the running engine and refuses a unit
that the live scorer cannot score. materials maps each attempt key to its materials; task N is attempt N.
Every refusal is a ScoringUnitError whose message is "<code>" or "<code>:<detail>". A push or import returns
bundle_error(code, message) with status 422; activation raises DataPackValidationError(message).
A detail names only safe locations (unit file paths, valid item ids, attempt keys, field paths, including refused
must_not_share keys), never an authored title, wording or field value. Engine refusals are scoring_unit_invalid:<engine code>. A package pin
whose recorded sha256 differs from the running scorer's bytes is scoring_engine_pin_mismatch:<path> (L539).
require_live_scoring runs at publication, activation, a bundle push and the validate endpoint: it checks the
family's unit and refuses a family without one with scoring_unit_required. check_version_label_unused refuses a
label that the library already stores with other unit bytes.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Mapping, Sequence
from functools import cache
from importlib.resources import files
from typing import Any

from aiw_scoring.engine_api import (ENGINE_RUBRICS, ResolvedBinding, RubricError, compile_unit,
                                    resolve_binding, step_questions, step_tiers, unit_pins, unit_sha256,
                                    version_pins)
from pydantic import TypeAdapter, ValidationError

from app.schemas.score_protocols import SCORING_UNIT_REQUIRED, StepsVersionLabel
from app.schemas.scoring_units import ScoringUnit
from app.schemas.source_packs import SourcePackMaterial
from app.schemas.task_families import TaskFamilyFlowConfig
from app.services.feedback_labels import check_task_feedback_labels
from app.services.scoring_unit_dimensions import check_dimensions
from app.services.scoring_unit_library import check_judged_wording, check_library, check_library_required, engine_refusal
from app.services.scoring_unit_validation import ScoringUnitError, check_binding
from app.services.steps_af_phrases import AF_PHRASES
from app.services.steps_binding import RECOVERY_DAY_PINS
from app.services.steps_wording import UNIT_KEYS, steps_wording

PACKAGE_PREFIX = 'src/aiw_research/'
UNIT_FOLDER, RECOVERY_DAY_FOLDER = 'scenario', 'rating'
LABEL = TypeAdapter(StepsVersionLabel)
FILE_MAX, FACTS_MAX, PART_MAX = 20_000, 64 * 1024, 255
# The locked level rule's weights (scoring_level_rule_not_locked keeps them); "pending" is refused.
TIERS = ('easy', 'medium', 'hard')
PREFIX = {'delegation': 'del', 'description': 'des', 'discernment': 'dis', 'diligence': 'dil'}
ITEM_ID = re.compile(r'(?:del|des|dis|dil)_[a-z][a-z0-9_]*')
ENGINE_CODE = re.compile(r'[a-z][a-z0-9_]{0,63}')
ITEM_MAX, QUESTION_MAX, PHRASE_MAX = 40, 120, 100
# aiw_scoring.packets.SOURCE_LABEL: the packet row label of a binding without primary_source_label.
ENGINE_SOURCE_LABEL = 'Request email'
# The candidate feedback forbidden pattern that the retirement removed with its last reader: confidence words
# (DESIGN.md section 8) and instrument words.
FORBIDDEN = re.compile(
    r'\b(?:confiden\w*|hidden|ground[\s_-]*truths?|answer[\s_-]*keys?|rubrics?|internal[\s_-]*diagnostic\w*|'
    r'reviewer[\s_-]*only|instructor[\s_-]*keys?|planted|seeded)\b', re.IGNORECASE)
_ENGINE_CODES = {
    'package_reference_required': 'scoring_rubric_base_not_engine',
    'derivation_base_version': 'scoring_rubric_base_not_engine',
    'binding_tier_source_mismatch': 'scoring_tier_source_mismatch',
    'derivation_tier_inventory': 'scoring_tiers_inventory',
}
# The must_not_share refusals that carry the entry location (task_N:must_not_share[i] and a field).
_LOCATED_CODES = frozenset({'invalid_facts_must_not_share', 'invalid_must_not_share_key',
                            'invalid_must_not_share_markers', 'invalid_must_not_share_source_ids',
                            'invalid_must_not_share_deliverables'})


@cache
def _engine() -> tuple[dict[str, str], frozenset[str], tuple[str, ...]]:
    """The running scorer's pins, every engine id, and the draft 13 derivation item ids."""
    pins = version_pins()
    spec = resolve_binding('study1', binding_sha256=pins['binding_sha256'],
                           facts_sha256=pins['facts_sha256']).rubric.specification
    steps = {step['id'] for row in spec['items'] for step in row['reduce'].get('steps', ())}
    ids = ({row['id'] for row in spec['items']} | {row['id'] for row in spec['gates']} | set(spec['sources'])
           | steps | set(spec['migrations']['retired_ids']) | set(step_questions()) | set(AF_PHRASES))
    return pins, frozenset(ids), tuple(row['id'] for row in spec['derivation']['items'])


def _section(unit: ScoringUnit) -> None:
    try:
        LABEL.validate_python(unit.version_label)
    except ValidationError:
        raise ScoringUnitError('scoring_version_label_invalid') from None
    names = {'binding': unit.binding, 'tiers': unit.tiers, 'wording': unit.wording}
    if unit.rubric not in ENGINE_RUBRICS:
        names['rubric'] = unit.rubric
    for key, path in names.items():
        if path is not None and path not in unit.files:
            raise ScoringUnitError(f'scoring_section_invalid:{key} names no unit file')
    named = [path for path in names.values() if path is not None]
    if len(named) != len(set(named)):
        raise ScoringUnitError('scoring_section_invalid:two keys name one file')


def _path_key(path: str) -> tuple[str, ...]:
    return tuple(unicodedata.normalize('NFC', part).casefold() for part in path.split('/'))


def _paths(unit: ScoringUnit) -> None:
    """Paths a pull can write side by side and read back unchanged (aiw_ops_lib/scoring_folder.py)."""
    folders = (UNIT_FOLDER, RECOVERY_DAY_FOLDER) if unit.version_label in RECOVERY_DAY_PINS else (UNIT_FOLDER,)
    files: dict[tuple[str, ...], str] = {}
    for path, text in unit.files.items():
        try:
            path.encode('utf-8')
        except UnicodeEncodeError:
            raise ScoringUnitError('scoring_file_path_invalid:a path is not valid UTF-8') from None
        if path.startswith(PACKAGE_PREFIX):
            raise ScoringUnitError(f'scoring_file_path_reserved:{path}')
        parts = path.split('/')
        if (len(parts) < 2 or parts[0] not in folders or '\\' in path
                or any(part in ('', '.', '..') or part.startswith('.') or len(part.encode('utf-8')) > PART_MAX
                       for part in parts)):
            raise ScoringUnitError(f'scoring_file_path_invalid:{path}')
        try:
            size = len(text.encode('utf-8'))
        except UnicodeEncodeError:
            raise ScoringUnitError(f'scoring_file_text_invalid:{path}') from None
        named = path in (unit.rubric, unit.binding, unit.tiers, unit.wording)
        if size > (FILE_MAX if named else FACTS_MAX):
            raise ScoringUnitError(f'scoring_file_too_large:{path}')
        files[_path_key(path)] = path
    if len(files) != len(unit.files):
        raise ScoringUnitError('scoring_file_path_invalid:two paths differ only in letter case or Unicode form')
    for key, path in files.items():
        if any(key[:end] in files for end in range(1, len(key))):
            raise ScoringUnitError(f'scoring_file_path_invalid:{path} is inside the path of another file')


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        return None


def _tiers(unit: ScoringUnit) -> None:
    if unit.tiers is None:
        return
    rows = _json(unit.files[unit.tiers])
    if not isinstance(rows, dict):
        raise ScoringUnitError('scoring_tiers_invalid:the tiers file is not a JSON object')
    for item, row in rows.items():
        if not isinstance(row, dict) or set(row) != {'tier', 'guess'} or type(row['guess']) is not bool:
            raise ScoringUnitError(f'scoring_tiers_invalid:{unit.tiers}')
        if row['tier'] not in TIERS:
            raise ScoringUnitError(f'scoring_tier_value_invalid:{unit.tiers}')


def _facts(unit: ScoringUnit) -> None:
    """Each unit facts sheet that the binding pins is a JSON object: the engine reads its keys."""
    binding = _json(unit.files[unit.binding])
    rows = binding.get('facts') if isinstance(binding, dict) else None
    for row in rows if isinstance(rows, list) else ():
        approved = row.get('approved') if isinstance(row, dict) else None
        path = approved.get('file') if isinstance(approved, dict) else None
        if isinstance(path, str) and path in unit.files and not isinstance(_json(unit.files[path]), dict):
            raise ScoringUnitError(f'scoring_facts_not_object:{path}')


def _candidates_engine(data: Any) -> dict | None:
    if not isinstance(data, dict) or 'candidates_contract' not in data:
        return None
    # Draft 16 changes the locked dil_9 row. Compilation checks the full contract.
    items = data.get('items')
    for path in ENGINE_RUBRICS:
        engine = json.loads(files('aiw_scoring').joinpath(path.removeprefix(PACKAGE_PREFIX)).read_bytes())
        if ('candidates_contract' in engine and data.get('base') == engine['base']
                and isinstance(items, list) and items[:len(engine['items'])] == engine['items']):
            return engine
    raise ScoringUnitError('scoring_unit_invalid:unit_rubric_locked')


def _rubric(unit: ScoringUnit) -> list[dict]:
    """The rubric's new items, checked before the engine compiles it."""
    if unit.rubric in ENGINE_RUBRICS:
        if unit.tiers is not None:
            raise ScoringUnitError('scoring_section_invalid:tiers names a file the rubric does not pin')
        return []
    data = _json(unit.files[unit.rubric])
    if not isinstance(data, dict):
        return []  # The engine refuses it with its own code.
    pinned = data.get('tiers', {}).get('file') if isinstance(data.get('tiers'), dict) else None
    if isinstance(pinned, str) and (None if pinned.startswith(PACKAGE_PREFIX) else pinned) != unit.tiers:
        raise ScoringUnitError('scoring_section_invalid:tiers names a file the rubric does not pin')
    _, engine_ids, engine_items = _engine()
    engine = _candidates_engine(data)
    if engine is not None:
        # compile_unit checks the engine's locked prefix and candidates contract.
        engine_items = tuple(row['id'] for row in engine['items'])
    items = data.get('items')
    rows = items if isinstance(items, list) else []
    new = []
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or not isinstance(row.get('id'), str) or row['id'] in engine_items:
            continue
        item = row['id']
        # The engine validates the numeric id form of a judged item.
        if ('judge' not in row and not ITEM_ID.fullmatch(item)) or len(item) > ITEM_MAX:
            raise ScoringUnitError(f'scoring_item_id_invalid:items[{index}]')
        if PREFIX.get(str(row.get('dimension'))) != item[:3]:
            raise ScoringUnitError(f'scoring_item_dimension_mismatch:{item}')
        if item in engine_ids:
            raise ScoringUnitError(f'scoring_item_id_engine_clash:{item}')
        new.append(row)
    return new


def _compile(unit: ScoringUnit) -> ResolvedBinding:
    _candidates_engine(_json(unit.files.get(unit.rubric, 'null')))
    # The wording file is not a pin; the app reads it (steps_wording).
    files = {path: text for path, text in unit.files.items() if path != unit.wording}
    try:
        return compile_unit(files, unit.rubric, unit.binding, unit.dimensions)
    except RubricError as exc:
        code, location = exc.code, exc.location
        if code == 'reference_hash_mismatch' and (location or '').startswith(PACKAGE_PREFIX):
            raise ScoringUnitError(f'scoring_engine_pin_mismatch:{location}') from None
        # The location names the locked engine fields; only these two get their own code.
        if code == 'unit_rubric_locked' and 'level_rule' in (location or '').split(', '):
            raise ScoringUnitError('scoring_level_rule_not_locked') from None
        if code == 'unit_rubric_locked' and 'base' in (location or '').split(', '):
            raise ScoringUnitError('scoring_rubric_base_not_engine') from None
        if code == 'outside_pin_extra':
            # The engine lists unit file paths that _paths accepted.
            raise ScoringUnitError(f'scoring_file_unused:{location}') from None
        if code in _LOCATED_CODES and location is not None:
            raise ScoringUnitError(f'scoring_unit_invalid:{code}:{location}') from None
        if code in _ENGINE_CODES:
            raise ScoringUnitError(_ENGINE_CODES[code]) from None
        # A unit without a library choice meets the dimension-set refusal here (L760).
        if code == 'unit_item_dimension_undeclared':
            raise ScoringUnitError(engine_refusal(exc) or code) from None
        # An engine detail can quote authored keys and values, so only the engine code goes out.
        raise ScoringUnitError(f"scoring_unit_invalid:{code if ENGINE_CODE.fullmatch(code) else 'engine'}") from None


def _compiled(unit: ScoringUnit, resolved: ResolvedBinding) -> None:
    check_library_required(resolved)
    spec = resolved.binding.specification
    facts = {row['approved']['file'] for row in spec['facts']}
    for path, text in unit.files.items():
        if path not in facts and len(text.encode('utf-8')) > FILE_MAX:
            raise ScoringUnitError(f'scoring_file_too_large:{path}')
    pins, engine = unit_pins(resolved), _engine()[0]
    if pins['levels_table_sha256'] != engine['levels_table_sha256']:
        raise ScoringUnitError('scoring_level_rule_not_locked')
    if unit.version_label in RECOVERY_DAY_PINS and pins != RECOVERY_DAY_PINS[unit.version_label]():
        raise ScoringUnitError(f'scoring_version_label_invalid:{unit.version_label} needs the Recovery Day pins')


def _wording(unit: ScoringUnit, resolved: ResolvedBinding, new: list[dict]) -> None:
    decoded = _json(unit.files[unit.wording]) if unit.wording is not None else None
    if unit.wording is not None and not isinstance(decoded, dict):
        raise ScoringUnitError('scoring_wording_form:the wording file is not a JSON object')
    tiered = step_tiers(resolved.rubric)
    own, engine_ids = {row['id'] for row in new}, _engine()[1]
    for item, row in (decoded or {}).items():
        if item in engine_ids:
            raise ScoringUnitError(f'scoring_wording_engine_override:{item}')
        if item not in own:
            raise ScoringUnitError(f'scoring_wording_unused:{unit.wording}')
        if (not isinstance(row, dict) or not {'question', 'phrase'} <= row.keys() <= UNIT_KEYS
                or not all(isinstance(text, str) for text in row.values())):
            raise ScoringUnitError(f'scoring_wording_form:{item}')
        if len(row['question']) > QUESTION_MAX or len(row['phrase']) > PHRASE_MAX:
            raise ScoringUnitError(f'scoring_wording_too_long:{item}')
        # A phrase fills "In this task you {0}." (steps_feedback.ONE_STEP).
        if any(not text or text != text.strip() or '{' in text or '}' in text or len(text.splitlines()) != 1
               for text in row.values()) or row['phrase'].endswith('.'):
            raise ScoringUnitError(f'scoring_wording_form:{item}')
        if FORBIDDEN.search(row['question']) or FORBIDDEN.search(row['phrase']):
            raise ScoringUnitError(f'scoring_wording_forbidden:{item}')
        if row.get('nested_in') == item:
            raise ScoringUnitError(f'scoring_item_nesting_invalid:{item}')
    # The rows above pass every steps_wording rule, so the merge raises nothing.
    wording = steps_wording(
        decoded,
        library_questions=resolved.library_questions, library_phrases=resolved.library_phrases,
    )
    for item, stronger in wording.nested_in.items():
        if item not in own:
            continue
        if (stronger not in tiered or tiered[stronger][0] != tiered[item][0]
                or stronger in wording.nested_in or item in wording.nested_in.values()):
            raise ScoringUnitError(f'scoring_item_nesting_invalid:{item}')
    for item in tiered:
        if item not in wording.questions or item not in wording.phrases:
            raise ScoringUnitError(f'scoring_item_unphrased:{item}')
    check_judged_wording(resolved, wording.questions)


def check_scoring_unit(unit: ScoringUnit, flow_config: TaskFamilyFlowConfig,
                       materials: Mapping[str, Sequence[SourcePackMaterial]]) -> None:
    """Refuse a unit that the live scorer cannot score for this flow config and these materials."""
    if flow_config.scoring_protocol != 'steps_v1':
        raise ScoringUnitError(f'scoring_protocol_retired:{flow_config.scoring_protocol}')
    _section(unit)
    _paths(unit)
    new = _rubric(unit)
    _tiers(unit)
    _facts(unit)
    check_library(unit)
    resolved = _compile(unit)
    _compiled(unit, resolved)
    check_dimensions(unit, resolved)
    check_binding(resolved, flow_config, materials, source_label=ENGINE_SOURCE_LABEL)
    _wording(unit, resolved, new)


def _live_scoring(config: TaskFamilyFlowConfig, unit: ScoringUnit | None,
                  materials: Mapping[str, Sequence[SourcePackMaterial]]) -> None:
    if config.scoring_protocol != 'steps_v1':
        raise ScoringUnitError(f'scoring_protocol_retired:{config.scoring_protocol}')
    if unit is None:
        # The package binding scores only sessions frozen without a unit.
        raise ScoringUnitError(SCORING_UNIT_REQUIRED)
    if config.scoring_binding is None:
        raise ScoringUnitError('flow_config_scoring_binding_required')
    # The score job reads these labels after the judge calls (steps_scoring cards evidence).
    try:
        check_task_feedback_labels(config.model_dump(mode='json'), materials)
    except ValueError as exc:
        raise ScoringUnitError(str(exc)) from None
    check_scoring_unit(unit, config, materials)


def require_live_scoring(config: TaskFamilyFlowConfig, unit: ScoringUnit | None,
                         materials: Mapping[str, Sequence[SourcePackMaterial]]) -> None:
    """Need steps_v1, a scoring unit and a binding that the live scorer scores: the family's feedback labels and
    its unit (check_scoring_unit). Raises DataPackValidationError with the refusal message. Stored families and
    snapshots of another protocol still read."""
    from app.services.data_pack_validation import DataPackValidationError

    try:
        _live_scoring(config, unit, materials)
    except ScoringUnitError as exc:
        raise DataPackValidationError(str(exc)) from exc


def check_version_label_unused(db: Any, tenant_id: str, unit: ScoringUnit) -> None:
    """Refuse a label that a stored revision of this tenant holds with other unit bytes (revisions are
    append-only, so they hold every unit the library ever stored)."""
    from sqlalchemy import select

    from app.models.assessments import ScenarioRevisionModel

    sha = unit_sha256(unit.model_dump(mode='json'))
    # Stored bundles are canonical compact JSON, so the label appears as this text.
    needle = '"version_label":' + json.dumps(unit.version_label, ensure_ascii=False)
    for text in db.scalars(select(ScenarioRevisionModel.bundle).where(
            ScenarioRevisionModel.tenant_id == tenant_id, ScenarioRevisionModel.bundle.contains(needle))):
        stored = json.loads(text).get('scoring')
        if stored and stored['version_label'] == unit.version_label and unit_sha256(stored) != sha:
            raise ScoringUnitError('scoring_version_label_reused')
