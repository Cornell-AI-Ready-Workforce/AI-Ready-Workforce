"""Production library scripts use the operator boundary, never bootstrap auth."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import UUID

from sqlalchemy import select

from scripts.seed_units import folder_unit
from scenario_bundle_fixtures import SMOKE
from test_authored_manifest_generation import _load_script


def run_operator_library_scripts(client, operator_headers, monkeypatch, tmp_path):
    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.models.events import PlatformOperatorAuditLogModel

    monkeypatch.setenv('AIW_OPERATOR_TOKEN', operator_headers['Authorization'].removeprefix('Bearer '))
    monkeypatch.setenv('AIW_API_BASE_URL', 'http://testserver')
    monkeypatch.setattr(get_settings(), 'runtime_env', 'production')
    assert client.post('/v1/auth/token', headers={'X-Bootstrap-Token': 'test'}, json={'role': 'admin', 'user_id': 'blocked', 'tenant_id': 'tenant_a'}).status_code == 403

    library_script = _load_script('scenario_library')
    original_client = library_script.httpx.Client
    paths = []

    def forward_request(req):
        paths.append(req.url.path)
        response = client.request(req.method, req.url.path, headers=dict(req.headers), content=req.content)
        # TestClient uses HTTPX2; the script still uses the HTTPX API required by LiteLLM.
        return library_script.httpx.Response(response.status_code, headers=response.headers, content=response.content)

    transport = library_script.httpx.MockTransport(forward_request)
    monkeypatch.setattr(library_script.httpx, 'Client', lambda **kwargs: original_client(**kwargs, transport=transport))

    def run(script, *args):
        monkeypatch.setattr(sys, 'argv', [script.__file__, *args])
        with redirect_stdout(StringIO()) as out:
            assert script.main() == 0
        return json.loads(out.getvalue())

    library_id = run(library_script, 'create')['organization_id']
    importer = _load_script('import_authored_assessment')
    manifest = str(SMOKE / 'manifest.yaml')
    draft = run(importer, '--manifest', manifest, '--available-to', 'all')
    family_id = draft['scenario_id']
    assert draft['status'] == 'draft' and draft['next_step'] == 'human_review'
    retry = run(importer, '--manifest', manifest, '--available-to', 'all')
    assert retry['replayed'] and retry['scenario_id'] == family_id
    exported = client.get(f'/v1/operator/scenario-library/scenarios/{family_id}/bundle', headers=operator_headers)
    assert exported.status_code == 200, exported.text
    assert exported.json()['bundle']['publish'] is None
    assert exported.json()['bundle']['scoring'] == folder_unit(SMOKE)
    # An invalid approval cannot change or publish the draft.
    invalid = tmp_path / 'invalid-publication'
    shutil.copytree(SMOKE, invalid)
    (invalid / 'publish.yaml').write_text('{}')
    monkeypatch.setattr(sys, 'argv', [
        importer.__file__, '--manifest', str(invalid / 'manifest.yaml'), '--publish', family_id,
    ])
    assert importer.main() != 0
    published = run(importer, '--manifest', manifest, '--publish', family_id)
    assert published['status'] == 'published' and published['version'] == draft['version'] + 1
    result = client.get('/v1/operator/scenarios/'+family_id, headers=operator_headers)
    assert result.status_code == 200, result.text
    assert result.json()['status'] == 'published'
    assert all(path.startswith('/v1/operator/scenario-library') for path in paths)
    with SessionLocal() as db:
        actions = list(db.scalars(select(PlatformOperatorAuditLogModel.action)))
    assert 'scenario_bundle_push' in actions
    assert 'scenario_bundle_import' in actions
    assert 'scenario_register' in actions
    return family_id, library_id


def test_operator_import_publish_assign_and_launch(client, operator_headers, admin_headers, monkeypatch, tmp_path):
    from app.repositories.runtime import session_repository

    family_id, _ = run_operator_library_scripts(client, operator_headers, monkeypatch, tmp_path)
    assigned = client.post('/v1/operator/organizations/tenant_a/scenarios',
        headers={**operator_headers, 'Idempotency-Key': 'support'}, json={'scenario_id': family_id})
    assert assigned.status_code == 201, assigned.text
    launched = client.post('/v1/sessions', headers=admin_headers, json={
        'task_family_id': assigned.json()['task_family_id'], 'candidate_id': 'candidate_1',
        'policy': {'workspace_runtime': 'candidate_workspace', 'raw_content_opt_in': False},
    })
    assert launched.status_code == 201, launched.text
    snapshot = session_repository.get_session(UUID(launched.json()['id'])).instrument_snapshot
    scoring = dict(snapshot['scoring_unit'])
    assert scoring.pop('unit_sha256')
    assert scoring == folder_unit(SMOKE)


def test_import_script_prepares_operator_import_without_database_url():
    root = Path(__file__).resolve().parents[3]
    script = root / 'apps/api/scripts/import_authored_assessment.py'
    code = (
        'import runpy, sys\n'
        'from pathlib import Path\n'
        'module = runpy.run_path(sys.argv[1])\n'
        'assert module["authored_bundle"](Path(sys.argv[2]))["scoring"]\n'
    )
    env = {key: value for key, value in os.environ.items() if not key.startswith('AIW_DATABASE')}
    result = subprocess.run(
        [sys.executable, '-c', code, str(script), str(SMOKE / 'manifest.yaml')],
        env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr
