"""seed_bundles imports a seed folder into the scenario library and assigns it; a rerun changes nothing (L538)."""
from __future__ import annotations

import pytest
from scenario_bundle_fixtures import SMOKE
from scripts.seed_bundles import import_seed, seed_bundle
from test_authored_manifest_generation import _TestPipelineClient


def _counts(client, operator_headers) -> tuple[int, int]:
    library = client.get('/v1/operator/scenarios', headers=operator_headers)
    assigned = client.get('/v1/operator/organizations/tenant_a/scenarios', headers=operator_headers)
    assert library.status_code == assigned.status_code == 200, (library.text, assigned.text)
    return len(library.json()['items']), len(assigned.json()['items'])


def test_seed_bundle_imports_and_assigns_once_with_the_old_seed_policy(client, operator_headers, admin_headers):
    from app.db.session import SessionLocal
    from app.models.assessments import AssessmentRunModel

    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    patches, patch = [], admin.patch
    admin.patch = lambda path, **kwargs: patches.append(kwargs['json_payload']) or patch(path, **kwargs)
    first = seed_bundle(operator, SMOKE / 'manifest.yaml', 'tenant_a', admin=admin)
    assert first['scenario_slug'] == 'seed-generator-smoke'
    assert _counts(client, operator_headers) == (1, 1)

    assert seed_bundle(operator, SMOKE / 'manifest.yaml', 'tenant_a', admin=admin) == first
    assert _counts(client, operator_headers) == (1, 1)
    # The assignment creates the run without the improvement bonus; only the first seed patches it.
    assert patches == [{'policy': {'improvement_bonus': True}}]
    with SessionLocal() as db:
        policy = db.get(AssessmentRunModel, first['run_id']).policy
    assert (policy['condition_assignment'], policy['feedback_condition'], policy['oral_defense_required'],
            policy['improvement_bonus']) == ('fixed', 'ai_feedback', False, True)


def test_import_seed_names_a_copy_and_reuses_its_import(client, operator_headers):
    operator = _TestPipelineClient(client, operator_headers)
    first = import_seed(operator, SMOKE, slug='e2e-library-fixture-b', name='E2E library fixture B')
    again = import_seed(operator, SMOKE, slug='e2e-library-fixture-b', name='E2E library fixture B')
    assert again['scenario_id'] == first['scenario_id']
    [listed] = client.get('/v1/operator/scenarios', headers=operator_headers).json()['items']
    assert (listed['id'], listed['slug'], listed['name']) == (first['scenario_id'], 'e2e-library-fixture-b',
                                                              'E2E library fixture B')


def test_import_seed_takes_the_replay_of_a_concurrent_first_import(client, operator_headers):
    operator = _TestPipelineClient(client, operator_headers)
    first = import_seed(operator, SMOKE, slug='seed-generator-smoke')
    post = operator.post

    def dry_run_before_the_other_import(path, **kwargs):
        # The other seeder's import committed after this seeder's dry run, so the import replays it (200).
        answer = post(path, **kwargs)
        return {**answer, 'scenario_id': None} if (kwargs.get('json_payload') or {}).get('dry_run') else answer

    operator.post = dry_run_before_the_other_import
    assert import_seed(operator, SMOKE, slug='seed-generator-smoke')['scenario_id'] == first['scenario_id']
    assert len(client.get('/v1/operator/scenarios', headers=operator_headers).json()['items']) == 1


def test_the_script_client_takes_any_listed_status(monkeypatch):
    from types import SimpleNamespace

    from scripts import generation_tooling

    statuses = iter([200, 201, 409])
    monkeypatch.setattr(generation_tooling.requests, 'request',
                        lambda *args, **kwargs: SimpleNamespace(status_code=next(statuses), json=dict, text='{}'))
    pipeline = generation_tooling.PipelineClient(base_url='http://local.test', token='test-only')
    for _ in range(2):
        assert pipeline.post('/v1/import', expected_status=(200, 201), step='import') == {}
    with pytest.raises(RuntimeError, match=r'^import failed: status=409 expected=\(200, 201\)'):
        pipeline.post('/v1/import', expected_status=(200, 201), step='import')


def test_seed_bundle_names_the_manifest_file(client, operator_headers, admin_headers):
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    with pytest.raises(ValueError, match='manifest.yaml'):
        seed_bundle(operator, SMOKE / 'publish.yaml', 'tenant_a', admin=admin)


def test_operator_sign_in_errors_name_the_operator_variables(monkeypatch):
    import httpx

    from scripts import seed_bundles

    monkeypatch.setenv('AIW_PLATFORM_OPERATOR_EMAILS', 'ops-qa@cornell.edu')
    monkeypatch.setenv('AIW_PLATFORM_OPERATOR_PASSWORD', 'test-only')
    with pytest.raises(ValueError, match=r'^AIW_PLATFORM_OPERATOR_EMAILS must be a JSON list, such as \["ops-qa'):
        seed_bundles.operator_client('http://local.test')

    monkeypatch.setenv('AIW_PLATFORM_OPERATOR_EMAILS', '["ops-qa@cornell.edu"]')
    client = httpx.Client
    refused = httpx.MockTransport(lambda request: httpx.Response(401, json={'detail': 'invalid credentials'}))
    monkeypatch.setattr(httpx, 'Client', lambda **kwargs: client(transport=refused, **kwargs))
    with pytest.raises(RuntimeError, match='PASSWORD match the stack running at http://local.test$'):
        seed_bundles.operator_client('http://local.test')
