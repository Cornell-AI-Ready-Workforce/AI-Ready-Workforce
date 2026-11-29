from scripts import aiw_ops  # noqa: F401
from aiw_ops_lib import scenario_bundles
from app.schemas.scoring_units import ScoringUnit
from scenario_bundle_fixtures import SMOKE, bundle_library, family_row, imported, push

__all__ = ['bundle_library']


def _unit(bundle):
    return ScoringUnit.model_validate(bundle['scoring']).model_dump(mode='json')


def test_a_successful_import_stores_the_bundle_unit(client, operator_headers, bundle_library):
    seed = scenario_bundles.read_folder(SMOKE)
    scenario_id = imported(client, operator_headers, seed)
    assert family_row(scenario_id).scoring_config == _unit(seed)


def test_a_successful_push_stores_the_bundle_unit(client, operator_headers, bundle_library):
    seed = scenario_bundles.read_folder(SMOKE)
    scenario_id = imported(client, operator_headers, seed)
    seed['scoring']['version_label'] = 'generator_smoke_v2'
    pushed = push(client, operator_headers, scenario_id, seed)
    assert pushed.status_code == 200, pushed.text
    assert family_row(scenario_id).scoring_config == _unit(seed)
