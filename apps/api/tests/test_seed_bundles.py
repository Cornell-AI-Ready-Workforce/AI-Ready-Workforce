"""seed_bundles imports a seed folder into the scenario library and assigns it; a rerun changes nothing (L538)."""
from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
import yaml
from scenario_bundle_fixtures import SMOKE, family_row, imported, revisions
from scripts.seed_bundles import import_seed, read_folder, seed_bundle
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
    assert [row.version for row in revisions(first['scenario_id'])] == [1]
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


def _changed_folder(tmp_path):
    folder = tmp_path / SMOKE.name
    shutil.copytree(SMOKE, folder)
    path = folder / 'publish.yaml'
    publish = yaml.safe_load(path.read_text(encoding='utf-8'))
    publish['governance_policy']['duration_minutes'] = 45
    path.write_text(yaml.safe_dump(publish, sort_keys=False), encoding='utf-8')
    return folder


def test_changed_seed_pushes_once_and_can_return_to_the_original_content(client, operator_headers, tmp_path):
    operator = _TestPipelineClient(client, operator_headers)
    slug = 'seed-generator-smoke'
    first = import_seed(operator, SMOKE, slug=slug)
    changed = _changed_folder(tmp_path)
    for folder, version in [(changed, 2), (changed, 2), (SMOKE, 3)]:
        result = import_seed(operator, folder, slug=slug)
        assert (result['scenario_id'], result['slug'], result['version']) == (first['scenario_id'], slug, version)
        assert [row.version for row in revisions(first['scenario_id'])] == list(range(1, version + 1))
    assert result['digest'] == first['digest']


def test_changed_seed_cannot_replace_an_unrelated_scenario(client, operator_headers, tmp_path):
    operator = _TestPipelineClient(client, operator_headers)
    operator.post('/v1/operator/scenario-library', expected_status=200, step='create library')
    slug = 'seed-generator-smoke'
    scenario_id = imported(client, operator_headers, slug=slug, key='manual-import')
    with pytest.raises(RuntimeError, match='scenario_slug_taken'):
        import_seed(operator, _changed_folder(tmp_path), slug=slug)
    assert [row.version for row in revisions(scenario_id)] == [1]


def test_changed_seed_preserves_a_manual_pin(client, operator_headers, admin_headers, tmp_path):
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    seed = import_seed(operator, SMOKE, slug='seed-generator-smoke')
    path = '/v1/operator/organizations/tenant_a/scenarios'
    manual = operator.post(path, expected_status=201, step='pin manually',
                           json_payload={'scenario_id': seed['scenario_id']}, headers={'Idempotency-Key': 'manual-pin'})
    with pytest.raises(RuntimeError, match='scenario_already_assigned'):
        seed_bundle(operator, _changed_folder(tmp_path) / 'manifest.yaml', 'tenant_a', admin=admin)
    assert operator.get(path, step='check manual pin')['items'] == [manual]


def test_qa_session_uses_the_changed_assignment(client, admin_headers, operator_headers, monkeypatch, tmp_path):
    from app.db.session import SessionLocal
    from app.models.sessions import SessionModel
    from scripts import seed_qa_session
    from seed_test_client import connect_seed

    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    first = seed_bundle(operator, SMOKE / 'manifest.yaml', 'tenant_a', admin=admin)
    manifest = _changed_folder(tmp_path) / 'manifest.yaml'
    connect_seed(monkeypatch, seed_qa_session, client, operator_headers)
    args = seed_qa_session._parser().parse_args(['--tenant-id', 'tenant_a', '--manifest', str(manifest)])
    session = seed_qa_session.seed_qa_session(args, progress=Mock())
    [current] = operator.get('/v1/operator/organizations/tenant_a/scenarios', step='check assignment')['items']
    assert (current['scenario_id'], current['source_version']) == (first['scenario_id'], 2)
    assert current['task_family_id'] != first['task_family_id']
    assert family_row(first['task_family_id']).governance_policy['duration_minutes'] == 30
    with SessionLocal() as db:
        family_id = db.get(SessionModel, session['session_id']).task_family_id
    assert family_id == current['task_family_id']
    assert family_row(family_id).governance_policy['duration_minutes'] == 45
    assert seed_bundle(operator, manifest, 'tenant_a', admin=admin) == current


@pytest.mark.parametrize('changed', [False, True])
def test_concurrent_seeders_share_one_revision_and_assignment(
    client, operator_headers, admin_headers, tmp_path, changed,
):
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    folder = _changed_folder(tmp_path)
    if changed:
        seed_bundle(operator, SMOKE / 'manifest.yaml', 'tenant_a', admin=admin)
    ready = Barrier(2, timeout=10)
    post = operator.post

    def post_together(path, **kwargs):
        if path.endswith('/push' if changed else '/import') and not kwargs['json_payload'].get('dry_run'):
            ready.wait()
        return post(path, **kwargs)

    operator.post = post_together
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(seed_bundle, operator, copy / 'manifest.yaml', 'tenant_a', admin=admin)
            for copy in (folder, shutil.copytree(folder, tmp_path / 'checkout' / folder.name))
        ]
        first, second = [call.result() for call in calls]
    assert first == second
    assert _counts(client, operator_headers) == (1, 1)
    assert len(revisions(first['scenario_id'])) == first['source_version'] == (2 if changed else 1)


def test_smoke_leaves_another_organizations_run_and_assignment_unchanged(
    client, operator_headers, admin_headers, tmp_path,
):
    from app.models.assessments import AssessmentRunModel, ScenarioAssignmentModel
    from test_scenario_assignment_modes import assign
    from test_scenario_version_reassignment import stored
    from test_ws23_organizations import create_org

    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    scenario = import_seed(operator, SMOKE, slug="seed-generator-smoke")["scenario_id"]
    other = create_org(client, operator_headers)
    assignment = assign(client, operator_headers, other, scenario).json()
    before = stored(ScenarioAssignmentModel, assignment["id"])
    run = stored(AssessmentRunModel, assignment["run_id"])
    first = seed_bundle(operator, SMOKE / "manifest.yaml", "tenant_a", admin=admin, smoke=True)
    assert first["scenario_id"] != scenario
    denied = assign(client, operator_headers, other, first["scenario_id"], key="foreign")
    assert denied.status_code == 409
    assert denied.json()["error_code"] == "scenario_unavailable"
    again = seed_bundle(operator, _changed_folder(tmp_path) / "manifest.yaml", "tenant_a", admin=admin, smoke=True)
    assert again["scenario_id"] != first["scenario_id"]
    assert [len(revisions(item["scenario_id"])) for item in (first, again)] == [1, 1]
    assert seed_bundle(operator, SMOKE / "manifest.yaml", "tenant_a", admin=admin, smoke=True) == first
    assert stored(ScenarioAssignmentModel, assignment["id"]) == before
    assert stored(AssessmentRunModel, assignment["run_id"]) == run
    assert len(revisions(scenario)) == 1
    cleanup = client.post("/v1/dev/organizations/cleanup", headers={"X-Bootstrap-Token": "aiw-bootstrap-dev"},
                          json={"dry_run": False})
    assert cleanup.status_code == 409
    assert "restricted scenario" in cleanup.text
    pins = operator.get("/v1/operator/organizations/tenant_a/scenarios", step="verify preserved pins")["items"]
    assert sorted(pin["id"] for pin in pins) == sorted([first["id"], again["id"]])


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
    with pytest.raises(RuntimeError, match='PASSWORD match the running stack$'):
        seed_bundles.operator_client('http://local.test')


@pytest.mark.parametrize("role,tenant,production", [
    ("admin", "other", False), ("hiring_manager", "target", False),
    ("admin", "target", True), ("admin", "target", None),
])
def test_seed_preflight_refuses_before_operator_writes(role, tenant, production):
    operator = Mock(base_url="http://local.test")
    admin = Mock(base_url=operator.base_url)
    admin.get.side_effect = lambda path, **kwargs: {
        "/v1/auth/session": {"role": role, "organization_id": tenant},
        "/v1/meta/version": {"production": production} if production is not None else {},
    }[path]
    operator.get.side_effect = admin.get.side_effect
    operator.post.side_effect = AssertionError("unexpected operator write")
    with pytest.raises(RuntimeError, match="seed"):
        seed_bundle(operator, SMOKE / "manifest.yaml", "target", admin=admin)


@pytest.mark.parametrize("closed", [True, False])
def test_repeat_seed_refuses_closed_run_or_lost_assignment(monkeypatch, closed):
    from scripts import seed_bundles

    operator = Mock(base_url="http://local.test")
    admin = Mock(base_url=operator.base_url)
    seed = {"scenario_id": "s", "version": 1, "slug": "seed-test"}
    monkeypatch.setattr(seed_bundles, "import_seed", Mock(return_value=seed))
    assigned = {"id": "pin", "scenario_id": "s", "source_version": 1, "removed_at": None, "run_id": "r"}
    operator.post.return_value = assigned
    operator.get.return_value = {"items": [assigned if closed else dict(assigned, id="replacement")]}
    policy = {"improvement_bonus": True, "condition_assignment": "fixed", "feedback_condition": "ai_feedback"}
    admin.get.side_effect = lambda path, **kwargs: {
        "/v1/auth/session": {"role": "admin", "organization_id": "target"},
        "/v1/meta/version": {"production": False},
        "/v1/assessment-runs/r": {"run": {"status": "closed" if closed else "active", "policy": policy}},
    }[path]
    with pytest.raises(RuntimeError, match="active run" if closed else "active assignment"):
        seed_bundle(operator, SMOKE / "manifest.yaml", "target", admin=admin)
    admin.patch.assert_not_called()


def test_smoke_refuses_a_scenario_that_an_operator_changed(client, operator_headers, admin_headers, tmp_path):
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    first = seed_bundle(operator, SMOKE / "manifest.yaml", "tenant_a", admin=admin, smoke=True)
    changed = read_folder(_changed_folder(tmp_path))
    operator.post(f"/v1/operator/scenario-library/scenarios/{first['scenario_id']}/push", expected_status=200,
                  step="push by hand", json_payload={"expected_version": 1, "bundle": changed, "dry_run": False})
    with pytest.raises(RuntimeError, match="Smoke never pushes"):
        seed_bundle(operator, SMOKE / "manifest.yaml", "tenant_a", admin=admin, smoke=True)
    assert len(revisions(first["scenario_id"])) == 2


def test_smoke_accepts_long_folder_names_and_keeps_them_apart(client, operator_headers, admin_headers, tmp_path):
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    scenarios = set()
    for name in ("a" * 94, "a" * 200, "a" * 199 + "b"):
        folder = shutil.copytree(SMOKE, tmp_path / name)
        first = seed_bundle(operator, folder / "manifest.yaml", "tenant_a", admin=admin, smoke=True)
        assert seed_bundle(operator, folder / "manifest.yaml", "tenant_a", admin=admin, smoke=True) == first
        scenarios.add(first["scenario_id"])
    assert len(scenarios) == 3


def test_smoke_accepts_a_long_organization_id(tmp_path):
    operator = Mock(base_url="http://local.test")
    operator.get.side_effect = [{"production": False}, {"items": []}]
    operator.post.return_value = {"organization_id": "library"}
    import_seed(operator, SMOKE, slug="smoke-generator-smoke", smoke_org="o" * 100)
    sent = operator.post.call_args.kwargs
    assert len(sent["headers"]["Idempotency-Key"]) <= 128
    assert sent["json_payload"]["organization_id"] == "o" * 100
    assert sent["json_payload"]["availability"] == "restricted"


def test_separate_checkouts_lock_the_same_origin_and_scenario(monkeypatch, tmp_path):
    import os
    from scripts import seed_bundles

    operator = Mock(base_url="https://api.example.test")
    admin = Mock(base_url=operator.base_url)
    admin.get.side_effect = lambda path, **kwargs: {
        "/v1/auth/session": {"role": "admin", "organization_id": "target"},
        "/v1/meta/version": {"production": False},
    }[path]
    monkeypatch.setattr(seed_bundles, "import_seed", Mock(return_value={"scenario_id": "s"}))
    locks = []

    def observe_lock(file, operation):
        locks.append(os.fstat(file).st_ino)
        raise RuntimeError("stop at lock")

    monkeypatch.setattr(seed_bundles.fcntl, "flock", observe_lock)
    for folder in (SMOKE, _changed_folder(tmp_path)):
        with pytest.raises(RuntimeError, match="stop at lock"):
            seed_bundle(operator, folder / "manifest.yaml", "target", admin=admin)
    assert locks[0] == locks[1]
    for host in ("localhost", "127.0.0.1", "[::1]"):
        operator.base_url = admin.base_url = f"http://{host}:8881"
        with pytest.raises(RuntimeError, match="stop at lock"):
            seed_bundle(operator, SMOKE / "manifest.yaml", "target", admin=admin)
    assert len(set(locks[-3:])) == 1


@pytest.mark.parametrize("production", [True, False])
def test_version_reports_production_mode(monkeypatch, production):
    from app.api.v1.endpoints import meta
    from app.core.runtime_mode import RuntimeMode

    monkeypatch.setattr(meta.get_settings(), "runtime_env", RuntimeMode.PRODUCTION if production else RuntimeMode.TEST)
    assert meta.meta_version().production is production


def test_unpin_keeps_an_assignment_that_replaced_the_old_pin(client, operator_headers, admin_headers, tmp_path):
    operator, admin = _TestPipelineClient(client, operator_headers), _TestPipelineClient(client, admin_headers)
    old = seed_bundle(operator, SMOKE / "manifest.yaml", "tenant_a", admin=admin)
    path = "/v1/operator/organizations/tenant_a/scenarios"
    request = operator.request
    replaced = []

    def replace_first(method, target, **kwargs):
        if method != "DELETE":
            return request(method, target, **kwargs)
        client.delete(f"{path}/{old['scenario_id']}", headers=operator_headers).raise_for_status()
        replaced.append(operator.post(path, expected_status=201, step="replace by hand",
                                      json_payload={"scenario_id": old["scenario_id"]},
                                      headers={"Idempotency-Key": "manual-pin"}))
        return request(method, target, **kwargs)

    operator.request = replace_first
    with pytest.raises(RuntimeError, match="scenario_assignment_changed"):
        seed_bundle(operator, _changed_folder(tmp_path) / "manifest.yaml", "tenant_a", admin=admin)
    assert operator.get(path, step="read pins")["items"] == replaced
