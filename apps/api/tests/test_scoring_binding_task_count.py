import copy
from types import SimpleNamespace

import pytest

from scripts import aiw_ops  # noqa: F401
from aiw_ops_lib import core, scenario_bundles, scenario_check
from scenario_bundle_fixtures import bundle_library, import_bundle, smoke_bundle, two_attempt_bundle

__all__ = ['bundle_library']


def test_two_task_flow_refuses_task_one_only_binding_on_import_and_offline_check(
    client, operator_headers, bundle_library, tmp_path,
):
    bundle = two_attempt_bundle()
    single = smoke_bundle()
    bundle['scoring'] = copy.deepcopy(single['scoring'])
    bundle['manifest']['flow_config']['scoring_binding'] = single['manifest']['flow_config']['scoring_binding']
    imported = import_bundle(client, operator_headers, bundle)
    assert imported.status_code == 422, imported.text
    assert imported.json()['error_code'] == 'scoring_binding_tasks_mismatch'
    for relative, body in scenario_bundles._render(bundle).items():
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding='utf-8')
    with pytest.raises(core.OpsError) as refused:
        scenario_check.check(SimpleNamespace(dir=tmp_path))
    assert refused.value.status == 422
    assert refused.value.api['error_code'] == 'scoring_binding_tasks_mismatch'
