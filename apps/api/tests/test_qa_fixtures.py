from pathlib import Path
from unittest.mock import Mock

import pytest


@pytest.mark.parametrize(("argv", "first"), [([], "ai-fluency-recovery-day-v3"),
                                             (["--manifest", str(Path(__file__).resolve().parents[3] / "examples/assessments/mint-manifests/html-formats-demo/manifest.yaml")], "html-formats-demo")])
def test_bootstrap_assigns_the_session_format_and_smoke_seeds_then_seeds_the_library(monkeypatch, argv, first):
    from scripts import qa_fixtures

    monkeypatch.delenv("AIW_QA_FAMILY_MANIFEST", raising=False)
    operator, admin_client, steps = Mock(), Mock(), []

    def seed_bundle(client, manifest, organization_id, *, admin):
        assert (client, admin) == (operator, admin_client)
        steps.append((manifest.parent.name, organization_id))
        return {"scenario_slug": f"seed-{manifest.parent.name}", "task_family_id": "family"}

    def seed_library(client, *, folder, count):
        assert (client, folder, count) == (operator, qa_fixtures.LIBRARY_FOLDER, 3)
        steps.append(("library", count))
        return {"scenarios": [{"slug": "generator-smoke"}]}

    monkeypatch.setattr(qa_fixtures, "load_local_runtime_env", lambda: None)
    monkeypatch.setattr(qa_fixtures.sys, "argv", ["qa_fixtures.py", "--tenant-id", "org_qa", *argv])
    monkeypatch.setattr(qa_fixtures, "operator_client", lambda base_url: operator)
    monkeypatch.setattr(qa_fixtures, "client_from_args", lambda args: admin_client)
    monkeypatch.setattr(qa_fixtures, "seed_bundle", seed_bundle)
    monkeypatch.setattr(qa_fixtures, "seed_library", seed_library)
    assert qa_fixtures.main() == 0
    assert steps == [(first, "org_qa"), ("generator-smoke", "org_qa"), ("deck-smoke", "org_qa"), ("library", 3)]


def test_bootstrap_reports_a_missing_operator_sign_in(monkeypatch, capsys):
    from scripts import qa_fixtures

    monkeypatch.delenv("AIW_PLATFORM_OPERATOR_EMAILS", raising=False)
    monkeypatch.delenv("AIW_PLATFORM_OPERATOR_PASSWORD", raising=False)
    monkeypatch.setattr(qa_fixtures, "load_local_runtime_env", lambda: None)
    monkeypatch.setattr(qa_fixtures.sys, "argv", ["qa_fixtures.py"])
    monkeypatch.setattr(qa_fixtures, "seed_bundle", Mock(side_effect=AssertionError("seeded without an operator")))
    assert qa_fixtures.main() == 1
    assert "AIW_PLATFORM_OPERATOR_PASSWORD" in capsys.readouterr().err
