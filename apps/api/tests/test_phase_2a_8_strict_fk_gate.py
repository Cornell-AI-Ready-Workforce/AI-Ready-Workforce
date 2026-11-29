"""Phase 2A.8 — strict cross-tenant FK gate.

Once Phase 2A.3's composite tenant-aware FKs are also declared in the
SQLAlchemy mapping (not just installed by the database baseline), the gate
flips to ``--strict`` by default. This file pins the new behaviour.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path



def _run_gate(*args: str) -> tuple[int, str]:
    repo_root = Path(__file__).resolve().parents[3]
    script = repo_root / "apps" / "api" / "scripts" / "check_no_cross_tenant_fks.py"
    result = subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        cwd=str(repo_root),
    )
    return result.returncode, result.stdout + result.stderr


def test_strict_is_default_and_passes() -> None:
    """The gate runs strict by default and exits 0 against the current schema."""
    code, out = _run_gate()
    assert code == 0, f"strict default failed:\n{out}"
    # The current SQLAlchemy mapping declares composite FKs for the 12
    # expand-phase children (Phase 2A.8). Strict mode should accept them.
    assert "Cross-tenant FK report" in out


def test_strict_explicit_flag_still_works() -> None:
    """Existing callers passing --strict explicitly continue to work."""
    code, _ = _run_gate("--strict")
    assert code == 0


def test_no_strict_flag_demotes_violations_to_warnings() -> None:
    """The --no-strict escape downgrades any violation to a warning."""
    code, _ = _run_gate("--no-strict")
    assert code == 0


def test_evaluate_function_reports_fk_count() -> None:
    """The internal evaluate() returns a non-zero FK count after 2A.8."""
    repo_root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(repo_root / "apps" / "api"))
    sys.path.insert(0, str(repo_root / "apps" / "api" / "scripts"))
    try:
        # Import via the file path because the scripts dir is not a package.
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "check_no_cross_tenant_fks_mod",
            repo_root / "apps" / "api" / "scripts" / "check_no_cross_tenant_fks.py",
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        report = module.evaluate(strict=True)
        assert report["fk_count"] >= 32, (
            f"expected at least 32 declared FKs after WS14 G-1, "
            f"got {report['fk_count']}"
        )
        assert report["required_fk_count"] == 18
        assert report["failures"] == []
    finally:
        sys.path.pop(0)
        sys.path.pop(0)


def test_evaluate_flags_synthetic_single_column_violation() -> None:
    """A simulated TENANT_OWNED → TENANT_OWNED single-column FK is flagged."""
    repo_root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(repo_root / "apps" / "api"))
    try:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "check_no_cross_tenant_fks_mod",
            repo_root / "apps" / "api" / "scripts" / "check_no_cross_tenant_fks.py",
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        # Construct a synthetic FK descriptor that the gate's checker would see.
        # The function classifies an FK as a violation when:
        #   - origin is TENANT_OWNED
        #   - target is not on the GLOBAL_FK_TARGETS allowlist
        #   - FK is not tenant-composite
        from app.models.tenancy_classification import TenancyKind

        synthetic = [
            {
                "child_table": "score_results",
                "parent_table": "sessions",
                "child_cols": ["session_id"],  # single-column → not composite
                "kind": TenancyKind.TENANT_OWNED,
                "tenant_composite": False,
            }
        ]
        failures, warnings = module.classify_fks(
            synthetic, strict=True, global_targets=module.GLOBAL_FK_TARGETS
        )
        assert failures, "synthetic single-column FK should fail in strict mode"
        assert not warnings  # strict mode escalates everything to failures

        # Same input under --no-strict becomes a warning, not a failure.
        failures, warnings = module.classify_fks(
            synthetic, strict=False, global_targets=module.GLOBAL_FK_TARGETS
        )
        assert not failures
        assert warnings
    finally:
        sys.path.pop(0)


def test_required_fk_presence_gate_flags_missing_relationship() -> None:
    """The gate now fails when an expected tenant-composite FK is absent."""
    repo_root = Path(__file__).resolve().parents[3]
    sys.path.insert(0, str(repo_root / "apps" / "api"))
    try:
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "check_no_cross_tenant_fks_mod",
            repo_root / "apps" / "api" / "scripts" / "check_no_cross_tenant_fks.py",
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)

        failures = module.required_fk_failures([])
        assert any("sessions(tenant_id, task_family_id)" in item for item in failures)
    finally:
        sys.path.pop(0)
