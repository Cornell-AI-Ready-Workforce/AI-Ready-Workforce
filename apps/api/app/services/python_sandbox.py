from __future__ import annotations

import ast
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from app.core.config import get_settings
from app.core.runtime_mode import is_production

ALLOWED_IMPORT_ROOTS = {
    "collections",
    "datetime",
    "functools",
    "itertools",
    "json",
    "math",
    "matplotlib",
    "numpy",
    "pandas",
    "re",
    "seaborn",
    "sklearn",
    "statistics",
    "typing",
}

BLOCKED_CALLS = {
    "__import__",
    "compile",
    "eval",
    "exec",
    "input",
    "open",
}

DEMO_RUNTIME_ROOT = Path(__file__).resolve().parents[2] / "fixtures" / "demo_runtime"


class PythonSandboxValidationError(ValueError):
    pass


def _validate_context_value(value: str, field_name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise PythonSandboxValidationError(f"runtime_context_invalid:{field_name}")
    if any(ch in normalized for ch in ("..", "/", "\\")):
        raise PythonSandboxValidationError(f"runtime_context_invalid:{field_name}")
    return normalized


def resolve_dataset_path(
    *,
    template_id: str | None,
    round_id: str | None,
    dataset_id: str | None,
) -> Path | None:
    if template_id is None and round_id is None and dataset_id is None:
        return None
    if template_id and round_id is None and dataset_id is None:
        # Template-only context selects no single CSV. DATASETS uses the caller's dataset map.
        return None
    if not template_id or not round_id or not dataset_id:
        raise PythonSandboxValidationError("runtime_context_incomplete")

    template = _validate_context_value(template_id, "template_id")
    round_name = _validate_context_value(round_id, "round_id")
    dataset = _validate_context_value(dataset_id, "dataset_id")

    # Round-scoped datasets are preferred. If absent, use explicit
    # template-shared datasets under `datasets/` for cross-round scripts.
    candidates = [
        DEMO_RUNTIME_ROOT / template / round_name / f"{dataset}.csv",
        DEMO_RUNTIME_ROOT / template / "datasets" / f"{dataset}.csv",
    ]
    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate

    raise PythonSandboxValidationError(
        f"runtime_dataset_not_found:{template}:{round_name}:{dataset}"
    )


def resolve_dataset_paths(template_id: str | None) -> dict[str, str]:
    """All dataset CSVs for a template, keyed by file stem, for the DATASETS global."""
    if not template_id or not template_id.strip():
        return {}
    template = _validate_context_value(template_id, "template_id")
    datasets_dir = DEMO_RUNTIME_ROOT / template / "datasets"
    if not datasets_dir.is_dir():
        return {}
    return {path.stem: str(path) for path in sorted(datasets_dir.glob("*.csv"))}


def _root_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return _root_name(node.value)
    return None


def validate_python_code(code: str) -> None:
    try:
        tree = ast.parse(code, mode="exec")
    except SyntaxError as exc:
        raise PythonSandboxValidationError("syntax_error") from exc

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".", 1)[0]
                if root not in ALLOWED_IMPORT_ROOTS:
                    raise PythonSandboxValidationError(
                        f"disallowed_import:{root}"
                    )
        elif isinstance(node, ast.ImportFrom):
            module = (node.module or "").split(".", 1)[0]
            if module not in ALLOWED_IMPORT_ROOTS:
                raise PythonSandboxValidationError(
                    f"disallowed_import:{module or 'unknown'}"
                )
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in BLOCKED_CALLS:
                raise PythonSandboxValidationError(
                    f"disallowed_python_operation:{node.func.id}"
                )
            root = _root_name(node.func)
            if root in {"os", "subprocess", "socket", "pathlib", "shutil"}:
                raise PythonSandboxValidationError(
                    f"disallowed_python_operation:{root}"
                )


_SANDBOX_RUNNER = r"""
import base64
import builtins
import contextlib
import io
import json
import os
import sys

# OpenBLAS reserves address space for each thread and defaults to one thread per host
# core, which exceeds the memory cap below before participant code starts.
os.environ["OPENBLAS_NUM_THREADS"] = "1"

payload = json.loads(sys.stdin.read())
segments = payload["segments"]
dataset_path = payload.get("dataset_path")
memory_limit_bytes = int(payload.get("memory_limit_bytes", 536870912))
cpu_limit_seconds = int(payload.get("cpu_limit_seconds", 8))
allowed_roots = set(payload.get("allowed_import_roots", []))

limit_errors = {}
try:
    import resource

    _LIMITS = (
        ("cpu_seconds", "RLIMIT_CPU", (cpu_limit_seconds, cpu_limit_seconds)),
        ("address_space_bytes", "RLIMIT_AS", (memory_limit_bytes, memory_limit_bytes)),
        ("file_size_bytes", "RLIMIT_FSIZE", (10485760, 10485760)),
    )
    for _key, _attr, _limit in _LIMITS:
        try:
            resource.setrlimit(getattr(resource, _attr), _limit)
        except Exception as exc:
            # Don't swallow: record which cap failed so the host can see that
            # this run was not fully sandboxed (the host fails closed in
            # production via the platform gate before reaching this code).
            limit_errors[_key] = f"{type(exc).__name__}: {exc}"
except Exception as exc:
    limit_errors["resource"] = f"{type(exc).__name__}: {exc}"

safe_builtin_names = [
    "abs",
    "all",
    "any",
    "bool",
    "dict",
    "divmod",
    "enumerate",
    "filter",
    "float",
    "format",
    "frozenset",
    "int",
    "isinstance",
    "iter",
    "len",
    "list",
    "map",
    "max",
    "min",
    "next",
    "pow",
    "print",
    "range",
    "repr",
    "reversed",
    "round",
    "set",
    "sorted",
    "str",
    "sum",
    "tuple",
    "type",
    "zip",
    "__build_class__",
    "Exception",
    "ArithmeticError",
    "AttributeError",
    "IndexError",
    "KeyError",
    "LookupError",
    "NameError",
    "OverflowError",
    "RuntimeError",
    "StopIteration",
    "TypeError",
    "ValueError",
    "ZeroDivisionError",
]

safe_builtins = {name: getattr(builtins, name) for name in safe_builtin_names}
orig_import = builtins.__import__

def limited_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = name.split(".", 1)[0]
    if root not in allowed_roots:
        raise ImportError(f"disallowed_import:{root}")
    return orig_import(name, globals, locals, fromlist, level)

safe_builtins["__import__"] = limited_import

safe_globals = {"__builtins__": safe_builtins, "__name__": "__main__"}
if dataset_path:
    safe_globals["DATASET_PATH"] = dataset_path
safe_globals["DATASETS"] = dict(payload.get("dataset_paths") or {})

stdout_buffer = io.StringIO()
stderr_buffer = io.StringIO()
artifacts = []
plot_url = None

try:
    import matplotlib

    matplotlib.use("Agg")
except Exception:
    pass

ok = True
error = None
failed_segment_index = None

last_index = len(segments) - 1
for index, segment in enumerate(segments):
    # Only the final segment's stdout/stderr are returned.
    stdout_buffer = io.StringIO()
    stderr_buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(stdout_buffer), contextlib.redirect_stderr(stderr_buffer):
            exec(compile(segment, "<sandbox>", "exec"), safe_globals, safe_globals)
    except Exception as exc:
        ok = False
        error = f"{type(exc).__name__}: {exc}"
        failed_segment_index = index
        break
    if index < last_index and "matplotlib.pyplot" in sys.modules:
        # Plots belong to the segment that created them: discard figures
        # left open by non-final segments so only the final segment's
        # figures are harvested below.
        try:
            sys.modules["matplotlib.pyplot"].close("all")
        except Exception:
            pass

try:
    import matplotlib.pyplot as plt

    for idx, fig_no in enumerate(plt.get_fignums(), start=1):
        fig = plt.figure(fig_no)
        image_bytes = io.BytesIO()
        fig.savefig(image_bytes, format="png", dpi=120, bbox_inches="tight")
        raw = image_bytes.getvalue()
        uri = "data:image/png;base64," + base64.b64encode(raw).decode("ascii")
        artifact = {
            "name": f"plot_{idx}.png",
            "mime_type": "image/png",
            "uri": uri,
            "bytes": len(raw),
            "kind": "plot",
        }
        artifacts.append(artifact)
        if plot_url is None:
            plot_url = uri
        plt.close(fig)
except Exception:
    pass

result = {
    "ok": ok,
    "stdout": stdout_buffer.getvalue() or None,
    "stderr": stderr_buffer.getvalue() or None,
    "runtime_error": error,
    "plot_url": plot_url,
    "artifacts": artifacts,
    "failed_segment_index": failed_segment_index,
    "limit_errors": limit_errors,
}
print(json.dumps(result))
"""

MAX_SEGMENTS = 24
MAX_COMBINED_SOURCE_CHARS = 60000


def _resource_limits_enforceable() -> bool:
    """The sandbox's memory cap (RLIMIT_AS) only takes effect on Linux; macOS
    rejects it, so the cap would silently not apply there. We only *guarantee*
    the resource caps on Linux, which is where production runs (containerized)."""
    return sys.platform.startswith("linux")


def run_python_sandbox(
    *,
    code: str | None = None,
    segments: list[str] | None = None,
    template_id: str | None = None,
    round_id: str | None = None,
    dataset_id: str | None = None,
    dataset_paths: dict[str, str] | None = None,
    timeout_seconds: int = 20,
    memory_limit_bytes: int = 512 * 1024 * 1024,
) -> dict[str, Any]:
    if segments is None:
        if code is None:
            raise PythonSandboxValidationError("python_sandbox_code_missing")
        segments = [code]
    if len(segments) > MAX_SEGMENTS:
        raise PythonSandboxValidationError("notebook_too_large")
    if sum(len(segment) for segment in segments) > MAX_COMBINED_SOURCE_CHARS:
        raise PythonSandboxValidationError("notebook_too_large")
    for segment in segments:
        validate_python_code(segment)
    # Fail closed: in production never execute untrusted notebook code on a
    # platform where the CPU/memory caps can't be enforced (rule 6 — no silent
    # fallback to an uncapped run).
    production_mode = is_production(get_settings().runtime_env)
    if production_mode and not _resource_limits_enforceable():
        raise PythonSandboxValidationError(
            f"python_sandbox_resource_limits_unenforceable:{sys.platform}"
        )
    dataset_path = resolve_dataset_path(
        template_id=template_id,
        round_id=round_id,
        dataset_id=dataset_id,
    )

    payload = {
        "segments": segments,
        "dataset_path": str(dataset_path) if dataset_path else None,
        "dataset_paths": dataset_paths or {},
        "memory_limit_bytes": memory_limit_bytes,
        "cpu_limit_seconds": timeout_seconds,
        "allowed_import_roots": sorted(ALLOWED_IMPORT_ROOTS),
    }

    started = time.perf_counter()
    try:
        completed = subprocess.run(
            [sys.executable, "-c", _SANDBOX_RUNNER],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=timeout_seconds + 2,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PythonSandboxValidationError("python_sandbox_timeout") from exc

    runtime_ms = max(1, int((time.perf_counter() - started) * 1000))
    if completed.returncode != 0:
        stderr = (completed.stderr or "").strip()
        raise PythonSandboxValidationError(
            f"python_sandbox_failed:{stderr or 'non_zero_exit'}"
        )

    try:
        parsed = json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise PythonSandboxValidationError("python_sandbox_invalid_result") from exc

    if not isinstance(parsed, dict):
        raise PythonSandboxValidationError("python_sandbox_invalid_payload")

    limit_errors = parsed.get("limit_errors") if isinstance(parsed.get("limit_errors"), dict) else {}
    # Fail closed (rule 6): the child records every resource cap it could not
    # apply. The platform gate above only proves the platform *can* enforce
    # limits; this proves they actually did. In production, refuse a run whose
    # caps were not fully applied rather than returning a successful-but-uncapped
    # result. (Dev/test tolerate it — the failure stays visible in limit_errors.)
    if limit_errors and production_mode:
        raise PythonSandboxValidationError(
            f"python_sandbox_resource_limits_not_applied:{sorted(limit_errors)}"
        )

    return {
        "ok": bool(parsed.get("ok", False)),
        "stdout": parsed.get("stdout"),
        "stderr": parsed.get("stderr"),
        "error": parsed.get("runtime_error"),
        "plot_url": parsed.get("plot_url"),
        "artifacts": parsed.get("artifacts") if isinstance(parsed.get("artifacts"), list) else [],
        "failed_segment_index": parsed.get("failed_segment_index"),
        "limit_errors": limit_errors,
        "runtime_ms": runtime_ms,
    }
