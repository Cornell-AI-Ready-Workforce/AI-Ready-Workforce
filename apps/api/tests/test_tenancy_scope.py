"""Tenancy selection preserves shared inputs and skips independent changes."""
from pathlib import Path

import pytest

from scripts import plan_ci


@pytest.mark.parametrize("path,required", [
    ("apps/app/components/candidate/report.tsx", False),
    ("apps/app/app/globals.css", False),
    ("architecture/identity-and-tenancy.md", False),
    ("apps/app/app/api/candidate/route.ts", True),
    ("apps/app/lib/auth.ts", True),
    ("apps/api/app/services/jobs.py", True),
    ("apps/api/alembic/versions/new_policy.py", True),
    ("apps/api/tests_tenancy_postgres/test_new_rls.py", True),
    ("apps/api/tests/conftest.py", True),
    ("apps/api/tests/fixtures/new.json", True),
    ("uv.lock", True),
    (".github/workflows/api-ci.yml", True),
    ("unclassified/new-input", True),
])
def test_tenancy_scope(path, required):
    assert plan_ci.tenancy_required([path], Path(__file__).resolve().parents[3]) is required


def test_shared_test_helpers_include_embedded_imports_transitive_and_deleted_files(tmp_path):
    tests = tmp_path / "apps/api/tests"
    suite = tmp_path / "apps/api/tests_tenancy_postgres"
    tests.mkdir(parents=True)
    suite.mkdir()
    (suite / "test_rls.py").write_text('probe = "from test_shared import seed"\n')
    (tests / "test_shared.py").write_text("from nested_helper import seed\n")
    (tests / "nested_helper.py").write_text("from deleted_helper import seed\n")
    (tests / "test_independent.py").write_text("def test_example(): pass\n")
    paths = ["apps/api/tests/deleted_helper.py"]
    assert plan_ci.tenancy_required(paths, tmp_path)
    assert plan_ci.tenancy_required(["apps/api/tests/test_shared.py"], tmp_path)
    assert not plan_ci.tenancy_required(["apps/api/tests/test_independent.py"], tmp_path)


def test_empty_or_missing_test_inventory_requires_tenancy(tmp_path):
    assert plan_ci.tenancy_required([], tmp_path)
    assert plan_ci.tenancy_required(["apps/api/tests/test_new.py"], tmp_path)


def test_mixed_changes_cannot_hide_a_tenancy_input():
    root = Path(__file__).resolve().parents[3]
    assert plan_ci.tenancy_required([
        "apps/app/components/label.tsx", "apps/api/app/core/principal_context.py",
    ], root)
