import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_api_examples_gate_validates_employer_deck_html(tmp_path, monkeypatch):
    from pydantic import ValidationError

    path = ROOT / 'apps/api/scripts/check_api_examples.py'
    spec = importlib.util.spec_from_file_location('check_api_examples_report_html', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    payload = json.loads((ROOT / 'apps/api/fixtures/api_examples.json').read_text())
    payload['employer_report_deck_deliverable']['content_html'] = {'invalid': 'type'}
    invalid = tmp_path / 'examples.json'
    invalid.write_text(json.dumps(payload))
    monkeypatch.setattr(module, 'EXAMPLES_PATH', invalid)
    with pytest.raises(ValidationError):
        module.main()


def test_api_examples_gate_validates_deck_transactions(tmp_path, monkeypatch):
    from pydantic import ValidationError
    path = ROOT / 'apps/api/scripts/check_api_examples.py'
    spec = importlib.util.spec_from_file_location('check_api_examples_deck', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    payload = json.loads((ROOT / 'apps/api/fixtures/api_examples.json').read_text())
    payload['candidate_workspace_deck_transaction']['request']['body']['ops'][0]['extra'] = True
    invalid = tmp_path / 'examples.json'
    invalid.write_text(json.dumps(payload))
    monkeypatch.setattr(module, 'EXAMPLES_PATH', invalid)
    with pytest.raises(ValidationError):
        module.main()


@pytest.mark.parametrize(('example', 'field'), [
    ('error_deck_html_invalid', 'rule'),
    ('error_stale_base_revision', 'current_revision'),
])
def test_api_examples_gate_validates_save_refusals(tmp_path, monkeypatch, example, field):
    from pydantic import ValidationError
    path = ROOT / 'apps/api/scripts/check_api_examples.py'
    spec = importlib.util.spec_from_file_location('check_api_examples_refusals', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    payload = json.loads((ROOT / 'apps/api/fixtures/api_examples.json').read_text())
    refusal = payload.setdefault(example, {
        'detail': 'invalid', 'error_code': 'invalid', 'error_detail': 'invalid', 'request_id': 'example',
    })
    refusal.pop(field, None)
    invalid = tmp_path / 'examples.json'
    invalid.write_text(json.dumps(payload))
    monkeypatch.setattr(module, 'EXAMPLES_PATH', invalid)
    with pytest.raises(ValidationError):
        module.main()


def test_api_examples_gate_rejects_empty_email_readiness_contract(
    tmp_path,
    monkeypatch,
) -> None:
    script_path = ROOT / "apps" / "api" / "scripts" / "check_api_examples.py"
    spec = importlib.util.spec_from_file_location(
        "check_api_examples",
        script_path,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    source_path = (
        ROOT / "apps" / "api" / "fixtures" / "api_examples.json"
    )
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    payload["email_delivery_readiness"] = {"response": {}}
    invalid_path = tmp_path / "api_examples.json"
    invalid_path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(module, "EXAMPLES_PATH", invalid_path)

    with pytest.raises(
        RuntimeError,
        match="email readiness response missing `status`",
    ):
        module.main()


def test_api_examples_gate_requires_job_request_correlation(
    tmp_path,
    monkeypatch,
) -> None:
    script_path = ROOT / "apps" / "api" / "scripts" / "check_api_examples.py"
    spec = importlib.util.spec_from_file_location(
        "check_api_examples_job_correlation",
        script_path,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    source_path = (
        ROOT / "apps" / "api" / "fixtures" / "api_examples.json"
    )
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    payload["job_status_pending"]["response"].pop("request_id", None)
    invalid_path = tmp_path / "api_examples.json"
    invalid_path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(module, "EXAMPLES_PATH", invalid_path)

    with pytest.raises(
        RuntimeError,
        match="`job_status_pending` missing `request_id`",
    ):
        module.main()


def test_api_examples_gate_requires_job_result_request_correlation(
    tmp_path,
    monkeypatch,
) -> None:
    script_path = ROOT / "apps" / "api" / "scripts" / "check_api_examples.py"
    spec = importlib.util.spec_from_file_location(
        "check_api_examples_job_result_correlation",
        script_path,
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    source_path = (
        ROOT / "apps" / "api" / "fixtures" / "api_examples.json"
    )
    payload = json.loads(source_path.read_text(encoding="utf-8"))
    payload["job_result_failed_permanent"]["response"].pop(
        "request_id",
        None,
    )
    invalid_path = tmp_path / "api_examples.json"
    invalid_path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(module, "EXAMPLES_PATH", invalid_path)

    with pytest.raises(
        RuntimeError,
        match=(
            "`job_result_failed_permanent` missing `request_id`"
        ),
    ):
        module.main()
