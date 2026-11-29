import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load_script():
    script_path = ROOT / "apps" / "api" / "scripts" / "two_tenant_frontend_smoke.py"
    spec = importlib.util.spec_from_file_location("two_tenant_frontend_smoke", script_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _stub_successful_smoke(monkeypatch, module):
    monkeypatch.setattr(
        module,
        "_bootstrap_tenant",
        lambda api, bootstrap_token, tenant_spec: (
            f"org_{tenant_spec.slug}",
            f"token-{tenant_spec.slug}",
        ),
    )
    monkeypatch.setattr(module, "_set_branding", lambda api, token, tenant_spec: None)
    monkeypatch.setattr(module, "_api_assertions", lambda api, tenant_spec, token: [])
    monkeypatch.setattr(module, "_frontend_assertions", lambda frontend_base, tenant_spec: [])


def _record_cleanup(monkeypatch, module):
    calls = []

    def cleanup(api, bootstrap_token, *, apply):
        calls.append((api, bootstrap_token, apply))
        return {
            "dry_run": not apply,
            "kept_slugs": ["aiw-demo"],
            "removed_slugs": ["tenant-smoke-a", "tenant-smoke-b"],
            "removed_tenant_ids": ["org_tenant-smoke-a", "org_tenant-smoke-b"],
        }

    monkeypatch.setattr(module, "_cleanup_dev_organizations", cleanup)
    return calls


def test_two_tenant_smoke_defaults_to_qa_stack_and_dry_run_cleanup(monkeypatch, capsys):
    module = _load_script()
    _stub_successful_smoke(monkeypatch, module)
    calls = _record_cleanup(monkeypatch, module)
    monkeypatch.delenv("AIW_API_BASE_URL", raising=False)
    monkeypatch.delenv("AIW_BOOTSTRAP_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", ["two_tenant_frontend_smoke.py"])

    assert module.main() == 0

    assert calls == [("http://127.0.0.1:8881", "aiw-bootstrap-dev", False)]
    output = capsys.readouterr().out
    assert "would remove" in output
    assert "tenant-smoke-a" in output


def test_two_tenant_smoke_applies_cleanup_only_with_flag(monkeypatch):
    module = _load_script()
    _stub_successful_smoke(monkeypatch, module)
    calls = _record_cleanup(monkeypatch, module)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "two_tenant_frontend_smoke.py",
            "--api-base-url",
            "http://api.test",
            "--bootstrap-token",
            "bootstrap-token",
            "--apply-cleanup",
        ],
    )

    assert module.main() == 0

    assert calls == [("http://api.test", "bootstrap-token", True)]


@pytest.mark.parametrize(("apply", "expected_dry_run"), [(False, True), (True, False)])
def test_cleanup_request_sends_dry_run_unless_applied(monkeypatch, apply, expected_dry_run):
    module = _load_script()
    requests = []

    def fake_http(method, url, *, headers=None, body=None):
        requests.append((method, url, headers, body))
        return 200, {"dry_run": expected_dry_run, "removed_slugs": [], "kept_slugs": ["aiw-demo"]}

    monkeypatch.setattr(module, "_http", fake_http)

    module._cleanup_dev_organizations("http://api.test", "bootstrap-token", apply=apply)

    assert requests == [
        (
            "POST",
            "http://api.test/v1/dev/organizations/cleanup",
            {"X-Bootstrap-Token": "bootstrap-token"},
            {"dry_run": expected_dry_run},
        )
    ]


def test_two_tenant_smoke_fails_when_cleanup_fails(monkeypatch, capsys):
    module = _load_script()
    _stub_successful_smoke(monkeypatch, module)

    def fail_cleanup(api, bootstrap_token, *, apply):
        raise RuntimeError("cleanup endpoint returned 500")

    monkeypatch.setattr(module, "_cleanup_dev_organizations", fail_cleanup)
    monkeypatch.setattr(sys, "argv", ["two_tenant_frontend_smoke.py"])

    assert module.main() == 1

    output = capsys.readouterr().out
    assert "cleanup: RuntimeError: cleanup endpoint returned 500" in output


def test_two_tenant_smoke_applies_cleanup_after_smoke_failure(monkeypatch, capsys):
    module = _load_script()
    _stub_successful_smoke(monkeypatch, module)
    monkeypatch.setattr(
        module,
        "_api_assertions",
        lambda api, tenant_spec, token: [f"{tenant_spec.slug}: expected failure"]
        if tenant_spec.slug == "tenant-smoke-a"
        else [],
    )
    calls = _record_cleanup(monkeypatch, module)
    monkeypatch.setattr(sys, "argv", ["two_tenant_frontend_smoke.py", "--apply-cleanup"])

    assert module.main() == 1

    assert [apply for _, _, apply in calls] == [True]
    output = capsys.readouterr().out
    assert "tenant-smoke-a: expected failure" in output
