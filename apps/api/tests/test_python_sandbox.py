"""Unit tests for the Python sandbox service: ordered-segment execution
(notebook re-execution core) and multi-dataset exposure via DATASETS."""

import json
import sys
from types import SimpleNamespace

import pytest

from app.services.python_sandbox import (
    PythonSandboxValidationError,
    resolve_dataset_paths,
    run_python_sandbox,
)


# ── Segment execution ─────────────────────────────────────────────────


def test_segments_share_state_and_return_only_final_output():
    result = run_python_sandbox(segments=["x = 2\nprint('seg0')", "print(x * 2)"])
    assert result["ok"] is True
    assert result["stdout"] == "4\n"
    assert result["failed_segment_index"] is None


def test_common_builtins_available_in_sandbox():
    # iter6-r4/r7 rehearsals: AI Assistant's reasonable snippet used next() and died
    # with NameError because the whitelist lacked everyday builtins. Ordinary
    # iteration/inspection builtins and common exception names must work.
    code = (
        "pairs = {'a': 1, 'b': 2}\n"
        "first = next(iter(pairs.items()))\n"
        "evens = list(filter(None, map(lambda n: n % 2 == 0 and n, range(6))))\n"
        "try:\n"
        "    pairs['missing']\n"
        "except KeyError:\n"
        "    caught = True\n"
        "print(repr(first), type(first).__name__, sorted(reversed(evens)), caught)\n"
    )
    result = run_python_sandbox(segments=[code])
    assert result["ok"] is True, result
    assert result["stdout"] == "('a', 1) tuple [2, 4] True\n"


def test_non_final_segment_plot_is_discarded():
    result = run_python_sandbox(
        segments=[
            "import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])",
            "x = 1",
        ]
    )
    assert result["ok"] is True
    assert result["plot_url"] is None
    assert result["artifacts"] == []


def test_final_segment_plot_is_returned():
    result = run_python_sandbox(
        segments=[
            "import matplotlib.pyplot as plt\nplt.plot([1, 2, 3])",
            "plt.plot([4, 5, 6])",
        ]
    )
    assert result["ok"] is True
    assert result["plot_url"] is not None
    assert len(result["artifacts"]) == 1
    assert result["artifacts"][0]["kind"] == "plot"


def test_failing_segment_stops_execution_and_reports_index():
    result = run_python_sandbox(
        segments=["raise ValueError('boom')", "print('never')"]
    )
    assert result["ok"] is False
    assert result["failed_segment_index"] == 0
    assert "boom" in (result["error"] or "")
    assert "never" not in (result["stdout"] or "")


def test_single_code_failure_sets_failed_segment_index_zero():
    result = run_python_sandbox(code="raise ValueError('boom')")
    assert result["ok"] is False
    assert result["failed_segment_index"] == 0


def test_single_code_success_has_no_failed_segment_index():
    result = run_python_sandbox(code="print('hi')\nprint(DATASETS)")
    assert result["ok"] is True
    assert result["stdout"] == "hi\n{}\n"
    assert result["failed_segment_index"] is None


def test_too_many_segments_rejected():
    with pytest.raises(PythonSandboxValidationError, match="notebook_too_large"):
        run_python_sandbox(segments=["x = 1"] * 25)


def test_oversized_combined_source_rejected():
    big = "x = 1  # " + "a" * 40000
    with pytest.raises(PythonSandboxValidationError, match="notebook_too_large"):
        run_python_sandbox(segments=[big, big])


def test_segment_validation_runs_before_spawn():
    with pytest.raises(PythonSandboxValidationError, match="disallowed_import:os"):
        run_python_sandbox(segments=["x = 1", "import os"])


# ── DATASETS exposure ─────────────────────────────────────────────────


def test_resolve_dataset_paths_survey_signal_template():
    paths = resolve_dataset_paths("tpl_assessment_survey_signal_v1")
    assert len(paths) >= 6
    assert "survey_responses_values" in paths
    assert "survey_responses_labels" in paths
    assert all(path.endswith(".csv") for path in paths.values())


def test_resolve_dataset_paths_unknown_template_is_empty():
    assert resolve_dataset_paths("tpl_does_not_exist") == {}
    assert resolve_dataset_paths(None) == {}


def test_sandbox_exposes_datasets_mapping():
    paths = resolve_dataset_paths("tpl_assessment_survey_signal_v1")
    result = run_python_sandbox(code="print(sorted(DATASETS))", dataset_paths=paths)
    assert result["ok"] is True
    assert "survey_responses_values" in (result["stdout"] or "")
    assert "survey_responses_labels" in (result["stdout"] or "")


# ── Resource-limit enforcement (audit: rlimit failures must not be swallowed) ──
#
# The child applied RLIMIT_CPU/AS/FSIZE under a blanket ``except Exception: pass``.
# If setrlimit failed, untrusted candidate code ran with NO caps and the failure
# was invisible. macOS rejects RLIMIT_AS outright, so the cap silently wouldn't
# apply there. Two guarantees now hold: (1) in production we refuse to run on a
# platform where the caps can't be enforced (fail closed, rule 6); (2) per-limit
# failures are reported in the result instead of swallowed.


def test_production_refuses_when_resource_limits_unenforceable(monkeypatch):
    from app.core.config import get_settings
    from app.services import python_sandbox

    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    monkeypatch.setattr(
        python_sandbox, "_resource_limits_enforceable", lambda: False
    )
    get_settings.cache_clear()
    try:
        with pytest.raises(
            PythonSandboxValidationError, match="resource_limits_unenforceable"
        ):
            run_python_sandbox(code="print('should never run')")
    finally:
        get_settings.cache_clear()


def test_production_runs_when_resource_limits_are_enforceable(monkeypatch):
    """A production run on which every cap applied (empty limit_errors) is
    returned normally. Mocked subprocess so this is deterministic across
    platforms — on macOS a real run can't apply RLIMIT_AS, which is exactly the
    case the fail-closed test above covers."""
    from app.core.config import get_settings
    from app.services import python_sandbox

    fake_stdout = json.dumps(
        {
            "ok": True,
            "stdout": "42\n",
            "stderr": None,
            "runtime_error": None,
            "plot_url": None,
            "artifacts": [],
            "failed_segment_index": None,
            "limit_errors": {},
        }
    )
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    monkeypatch.setattr(python_sandbox, "_resource_limits_enforceable", lambda: True)
    monkeypatch.setattr(
        python_sandbox.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=fake_stdout, stderr=""),
    )
    get_settings.cache_clear()
    try:
        result = run_python_sandbox(code="print(6 * 7)")
    finally:
        get_settings.cache_clear()
    assert result["ok"] is True
    assert result["stdout"] == "42\n"
    assert result["limit_errors"] == {}
    assert result["stdout"] == "42\n"




def test_result_reports_limit_failures_instead_of_swallowing():
    result = run_python_sandbox(code="print('x')")
    assert isinstance(result["limit_errors"], dict)
    if sys.platform == "darwin":
        # macOS rejects RLIMIT_AS, so that failure must be *recorded* (not
        # swallowed) with the exception text — this pins the no-swallow behavior
        # on the dev platform; on Linux all caps apply and the dict is empty.
        assert "address_space_bytes" in result["limit_errors"]
        assert "ValueError" in result["limit_errors"]["address_space_bytes"]


def test_production_rejects_run_when_a_resource_limit_was_not_applied(monkeypatch):
    """Fail closed: if the child reports any cap it could not apply, a production
    run must be refused, not returned as a successful (uncapped) result. Models a
    runtime setrlimit failure on production Linux (seccomp/cgroup/gVisor)."""
    from app.core.config import get_settings
    from app.services import python_sandbox

    fake_stdout = json.dumps(
        {
            "ok": True,
            "stdout": "x",
            "stderr": None,
            "runtime_error": None,
            "plot_url": None,
            "artifacts": [],
            "failed_segment_index": None,
            "limit_errors": {"address_space_bytes": "ValueError: current limit exceeds maximum limit"},
        }
    )
    monkeypatch.setenv("AIW_RUNTIME_ENV", "production")
    # Pass the platform gate so we exercise the post-run enforcement, not the
    # pre-spawn platform refusal.
    monkeypatch.setattr(python_sandbox, "_resource_limits_enforceable", lambda: True)
    monkeypatch.setattr(
        python_sandbox.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=fake_stdout, stderr=""),
    )
    get_settings.cache_clear()
    try:
        with pytest.raises(PythonSandboxValidationError, match="resource_limits_not_applied"):
            python_sandbox.run_python_sandbox(code="print('x')")
    finally:
        get_settings.cache_clear()


def test_non_production_tolerates_unapplied_resource_limit(monkeypatch):
    """Dev (non-production) must still return the run even when a cap was not
    applied — the failure is reported in limit_errors, not fatal."""
    from app.core.config import get_settings
    from app.services import python_sandbox

    fake_stdout = json.dumps(
        {
            "ok": True,
            "stdout": "x",
            "stderr": None,
            "runtime_error": None,
            "plot_url": None,
            "artifacts": [],
            "failed_segment_index": None,
            "limit_errors": {"address_space_bytes": "ValueError: nope"},
        }
    )
    monkeypatch.setattr(
        python_sandbox.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=0, stdout=fake_stdout, stderr=""),
    )
    get_settings.cache_clear()
    try:
        result = python_sandbox.run_python_sandbox(code="print('x')")
    finally:
        get_settings.cache_clear()
    assert result["ok"] is True
    assert "address_space_bytes" in result["limit_errors"]
