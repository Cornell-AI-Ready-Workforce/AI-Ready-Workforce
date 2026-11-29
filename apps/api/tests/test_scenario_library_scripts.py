"""Production library scripts use the operator boundary, never bootstrap auth."""
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from sqlalchemy import select

from family_unit import store_missing_unit
from scripts.seed_units import folder_unit
from helpers import valid_publish_payload
from scenario_bundle_fixtures import SMOKE
from pipeline_test_client import VALIDATE
from test_authored_manifest_generation import _load_script


def run_operator_library_scripts(client, operator_headers, monkeypatch, tmp_path):
    from app.core.config import get_settings
    from app.core.principal_context import PrincipalContext, with_principal
    from app.db.session import SessionLocal
    from app.models.events import PlatformOperatorAuditLogModel
    from app.models.instruments import TaskFamilyModel
    from app.services.jobs import process_jobs_until_empty
    from scripts import generation_tooling

    monkeypatch.setenv('AIW_OPERATOR_TOKEN', operator_headers['Authorization'].removeprefix('Bearer '))
    monkeypatch.setenv('AIW_API_BASE_URL', 'http://testserver')
    monkeypatch.setattr(get_settings(), 'runtime_env', 'production')
    assert client.post('/v1/auth/token', headers={'X-Bootstrap-Token': 'test'}, json={'role': 'admin', 'user_id': 'blocked', 'tenant_id': 'tenant_a'}).status_code == 403
    paths = []
    def request(method, url, *, headers, json, timeout):
        path = urlsplit(url).path
        paths.append(path)
        if '/jobs/' in path:
            process_jobs_until_empty()
        if method == 'POST' and (validated := VALIDATE.search(path)):
            # No API stores a unit on the imported draft (pipeline_test_client): it gets the folder's own, written
            # as the library tenant, since the family row is under forced RLS in PostgreSQL.
            with with_principal(PrincipalContext(tenant_id=library_id, user_id='test', actor_type='staff', roles=('admin',))):
                store_missing_unit(validated.group(1), folder_unit(SMOKE))
        return client.request(method, path, headers=headers, json=json)
    monkeypatch.setattr(generation_tooling.requests, 'request', request)
    monkeypatch.setattr(generation_tooling.requests, 'post', lambda *a, **kw: (_ for _ in ()).throw(AssertionError('bootstrap used')))

    library_script = _load_script('scenario_library')
    original_client = library_script.httpx.Client
    def forward_request(req):
        response = client.request(req.method, req.url.path, headers=dict(req.headers), content=req.content)
        # TestClient uses HTTPX2; the script still uses the HTTPX API required by LiteLLM.
        return library_script.httpx.Response(response.status_code, headers=response.headers, content=response.content)

    transport = library_script.httpx.MockTransport(forward_request)
    monkeypatch.setattr(library_script.httpx, 'Client', lambda **kwargs: original_client(**kwargs, transport=transport))
    monkeypatch.setattr(sys, 'argv', ['scenario_library.py', 'create'])
    assert library_script.main() == 0
    from app.services.scenarios import library_organization
    from app.services import job_dispatch
    with SessionLocal() as db:
        library_id = library_organization(db).id
    monkeypatch.setattr(job_dispatch, 'list_tenants_with_pending_jobs', lambda **kwargs: [library_id])
    manifest = SMOKE / 'manifest.yaml'
    importer = _load_script('import_authored_assessment')
    monkeypatch.setattr(sys, 'argv', ['import_authored_assessment.py', '--manifest', str(manifest)])
    assert importer.main() == 0
    from app.services.org_portal import operator_target
    from app.core.principal_context import PlatformOperatorContext
    op = PlatformOperatorContext(subject='operator@cornell.edu')
    from app.models.assessments import ScenarioRegistrationModel
    # The PostgreSQL suite shares one library; other tests leave registered scenarios in it.
    unregistered = ~select(ScenarioRegistrationModel.id).where(ScenarioRegistrationModel.id == TaskFamilyModel.id).exists()
    with operator_target(op, library_id), SessionLocal() as db:
        family = db.scalar(select(TaskFamilyModel).where(TaskFamilyModel.tenant_id == library_id, unregistered))
        family_id = family.id
        assert family.status != 'published'
    template = tmp_path / 'publish.yaml'
    template.write_text(yaml.safe_dump(valid_publish_payload()))
    publisher = _load_script('publish_family')
    monkeypatch.setattr(sys, 'argv', ['publish_family.py', '--family', family_id, '--manifest', str(manifest), '--template', str(template)])
    assert publisher.main() == 0
    monkeypatch.setattr(sys, 'argv', ['scenario_library.py', 'register', '--family', family_id, '--slug', 'generator-smoke'])
    assert library_script.main() == 0
    result = client.get('/v1/operator/scenarios/'+family_id, headers=operator_headers)
    assert result.status_code == 200, result.text
    assert result.json()['status'] == 'published'
    assert all(path.startswith('/v1/operator/scenario-library/') for path in paths)
    with SessionLocal() as db:
        actions = list(db.scalars(select(PlatformOperatorAuditLogModel.action)))
    assert 'scenario_library_publish' in actions
    assert 'scenario_library_import' in actions
    assert 'scenario_register' in actions
    return family_id, library_id


def test_production_import_publish_register_with_operator_token(client, operator_headers, monkeypatch, tmp_path):
    run_operator_library_scripts(client, operator_headers, monkeypatch, tmp_path)


def test_import_script_prepares_operator_import_without_database_url():
    # A subprocess gives a clean import state; this pytest process already holds settings.
    root = Path(__file__).resolve().parents[3]
    script = root / 'apps/api/scripts/import_authored_assessment.py'
    manifest = root / 'examples/assessments/mint-manifests/generator-smoke/manifest.yaml'
    code = (
        'import importlib.util, sys\n'
        'from pathlib import Path\n'
        'spec = importlib.util.spec_from_file_location("importer", sys.argv[1])\n'
        'module = importlib.util.module_from_spec(spec)\n'
        'spec.loader.exec_module(module)\n'
        'args = module._parser().parse_args(["--manifest", sys.argv[2]])\n'
        'assert module.client_from_args(args).operator_library\n'
        'module.load_manifest(Path(sys.argv[2]))\n'
    )
    env = {key: value for key, value in os.environ.items() if not key.startswith('AIW_DATABASE')}
    env['AIW_OPERATOR_TOKEN'] = 'operator-token'
    result = subprocess.run(
        [sys.executable, '-c', code, str(script), str(manifest)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
