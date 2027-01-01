"""Push codes for library admission; selection rules remain in the scoring engine (L618)."""

import hashlib
import json
import re
from collections.abc import Mapping
from importlib.resources import files
from pathlib import PurePosixPath

from aiw_scoring.engine_api import LIBRARY_SNAPSHOT_PATH, ResolvedBinding, RubricError, compile_unit, judged_item_titles

from app.schemas.scoring_units import ScoringUnit
from app.services.scoring_unit_validation import ScoringUnitError

ITEM = re.compile(r'(?:del|des|dis|dil)_[a-z0-9_]{1,36}')
ENGINE_CODES = {
    'unit_library_snapshot_unknown': 'scoring_library_snapshot_unknown',
    'unit_item_hash_mismatch': 'scoring_item_hash_mismatch',
    'unit_item_tier_mismatch': 'scoring_item_tier_mismatch',
    'unit_item_dimension_undeclared': 'scoring_item_dimension_undeclared',
    'unit_gate_parent_missing': 'scoring_gate_parent_missing',
    'unit_gate_required': 'scoring_gate_required',
    'unit_library_exclude_conflict': 'scoring_library_exclude_conflict',
    'unit_library_plan_mismatch': 'scoring_library_plan_mismatch',
}


def check_judged_wording(resolved: ResolvedBinding, questions: Mapping[str, str]) -> None:
    """Compare validated wording with the engine's authenticated heading titles (F9)."""
    for item, title in judged_item_titles(resolved.rubric).items():
        if questions[item] != title:
            raise ScoringUnitError(f'scoring_judged_question_mismatch:{item}')


def check_library_required(resolved: ResolvedBinding) -> None:
    """Draft 16 needs the frozen question. The builder compiles before it selects a library."""
    spec = resolved.rubric.specification
    derivation = spec.get('derivation', {})
    contract = derivation.get('candidates_contract')
    if (contract and contract['generation']['file'].endswith('/study1-draft16-generation.json')
            and not spec.get('library', derivation.get('library'))):
        raise ScoringUnitError('scoring_draft16_library_required')


def check_library(unit: ScoringUnit) -> None:
    try:
        data = json.loads(unit.files.get(unit.rubric, 'null'))
    except ValueError:
        return  # The ordinary unit compiler owns malformed rubric JSON.
    if not isinstance(data, dict) or 'library' not in data:
        return
    choice = data['library']
    pin = choice.get('snapshot') if isinstance(choice, dict) else None
    if isinstance(pin, dict):
        path = PurePosixPath(pin['file']) if isinstance(pin.get('file'), str) else None
        # The engine gives unknown snapshots and pin mismatches one code; push needs two.
        if (path is not None and str(path) == LIBRARY_SNAPSHOT_PATH.format(name=path.stem)
                and pin.get('block') == 'document'):
            resource = files('aiw_scoring').joinpath('schemas/library/snapshots', f'{path.stem}.json')
            if not resource.is_file():
                raise ScoringUnitError(f'scoring_library_snapshot_unknown:{path}')
            raw = resource.read_bytes()
            if hashlib.sha256(raw).hexdigest() != pin.get('sha256'):
                raise ScoringUnitError(f'scoring_library_snapshot_pin_mismatch:{path}')
            # Draft 16 has its own Description plan. Detect a mixed engine before
            # the compiler compares the individual dimensions of the two plans.
            contract = data.get('candidates_contract')
            plan = json.loads(raw).get('generation_plan')
            if plan and isinstance(contract, dict) and contract.get('generation') != plan:
                raise ScoringUnitError('scoring_library_plan_mismatch')
    try:
        compile_unit({path: text for path, text in unit.files.items() if path != unit.wording},
                     unit.rubric, unit.binding, unit.dimensions)
    except RubricError as exc:
        refusal = engine_refusal(exc)
        if refusal is None:
            return  # The existing check retains every other engine refusal and its mapping.
        raise ScoringUnitError(refusal) from None


def engine_refusal(exc: RubricError) -> str | None:
    """The push code of a library or dimension-set refusal (ENGINE_CODES), or None for another engine code."""
    mapped = ENGINE_CODES.get(exc.code)
    if mapped is None:
        return None
    # Track 2's item codes carry their id in the message, not RubricError.location.
    detail = str(exc).partition(':')[2].strip()
    location = detail if ITEM.fullmatch(detail) else None
    if exc.code == 'unit_library_snapshot_unknown':
        location = 'library.snapshot'
    return mapped + (f':{location}' if location else '')
