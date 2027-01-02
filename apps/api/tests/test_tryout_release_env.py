"""A release drops the retired settings that a live task definition still holds."""
import json
import pytest
from deploy_test_env import fake_deploy_values as fake_deploy_values
from scripts.derive_aws_service_release_env import AwsServiceReleaseEnvError
from test_aws_service_release_env import _task_definition_files, _task_document, _primary_container, _write_task_document, _derive

pytestmark = pytest.mark.usefixtures("fake_deploy_values")


def test_prior_tryout_environment_requires_both_declared_drops(tmp_path):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths['api'])
    container = _primary_container(document, 'api')
    retired = ('AIW_OPEN_ENTRY_TENANT_ID', 'AIW_OPEN_ENTRY_RUN_ID')
    container['environment'].extend({'name': name, 'value': 'prior-entry'} for name in retired)
    _write_task_document(paths['api'], document)
    with pytest.raises(AwsServiceReleaseEnvError, match='unexpected AIW_OPEN_ENTRY_.*AIW_FAST_LANE_ENV_DEVIATIONS'):
        _derive(paths)
    deviations = tmp_path / 'deviations.json'
    declarations = [{'service': 'api', 'name': name, 'action': 'drop'} for name in retired]
    deviations.write_text(json.dumps(declarations[:1]))
    with pytest.raises(AwsServiceReleaseEnvError, match='unexpected AIW_OPEN_ENTRY_RUN_ID'):
        _derive(paths, env_deviations=deviations)
    deviations.write_text(json.dumps(declarations))
    values = _derive(paths, env_deviations=deviations)
    assert not any(name in values for name in retired)


@pytest.mark.parametrize('service', ['api', 'worker'])
def test_retired_executor_setting_needs_no_declared_drop(tmp_path, service):
    paths = _task_definition_files(tmp_path)
    document = _task_document(paths[service])
    _primary_container(document, service)['environment'].append(
        {'name': 'AIW_SESSION_EXECUTOR_BACKEND', 'value': 'disabled'})
    _write_task_document(paths[service], document)
    assert 'AIW_SESSION_EXECUTOR_BACKEND' not in _derive(paths)
