"""Bundle admission, persistence and stored-label uniqueness."""

import copy
import json

import pytest

from scripts import aiw_ops  # noqa: F401
from aiw_ops_lib import scenario_bundles
from app.schemas.scoring_units import ScoringUnit
from app.services import scoring_unit_checks as checks
from scenario_bundle_fixtures import SMOKE, bundle_library, family_row, import_bundle, imported, push, revisions

__all__ = ["bundle_library"]

def _seed() -> dict:
    return scenario_bundles.read_folder(SMOKE)


def test_import_and_push_refuse_a_unit_with_its_code_and_store_the_seed_unit(client, operator_headers, bundle_library):
    bad = _seed()
    bad['scoring']['version_label'] = 'Generator_smoke_v1'
    refused = import_bundle(client, operator_headers, bad)
    assert (refused.status_code, refused.json()['error_code']) == (422, 'scoring_version_label_invalid'), refused.text
    scenario_id = imported(client, operator_headers, _seed(), key='import-2')
    pushed = push(client, operator_headers, scenario_id, bad)
    assert (pushed.status_code, pushed.json()['error_code']) == (422, 'scoring_version_label_invalid'), pushed.text
    assert [json.loads(row.bundle)['scoring']['version_label'] for row in revisions(scenario_id)] == ['generator_smoke_v1']


def test_import_and_push_store_the_bundle_unit_on_the_family(client, operator_headers, bundle_library):
    seed = _seed()
    scenario_id = imported(client, operator_headers, seed)
    assert family_row(scenario_id).scoring_config == ScoringUnit.model_validate(seed['scoring']).model_dump(mode='json')
    seed['scoring']['version_label'] = 'generator_smoke_v2'
    pushed = push(client, operator_headers, scenario_id, seed)
    assert pushed.status_code == 200, pushed.text
    assert family_row(scenario_id).scoring_config['version_label'] == 'generator_smoke_v2'


def test_a_stored_label_with_other_unit_bytes_is_refused(client, operator_headers, bundle_library):
    from app.db.session import SessionLocal

    scenario_id = imported(client, operator_headers, _seed())
    tenant = revisions(scenario_id)[0].tenant_id
    same = ScoringUnit.model_validate(_seed()['scoring'])
    changed = copy.deepcopy(_seed()['scoring'])
    changed['files'][changed['binding']] += '\n'
    with SessionLocal() as db:
        checks.check_version_label_unused(db, tenant, same)
        checks.check_version_label_unused(db, 'org_other', ScoringUnit.model_validate(changed))
        with pytest.raises(checks.ScoringUnitError, match='^scoring_version_label_reused$'):
            checks.check_version_label_unused(db, tenant, ScoringUnit.model_validate(changed))
