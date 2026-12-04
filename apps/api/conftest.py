"""Backend pytest runs from the repository root.

From apps/api a bare run also collects the PostgreSQL tenancy suite, which needs
its own database roles and fails with harness errors.
"""

from pathlib import Path

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    if hasattr(config, "workerinput"):
        return
    root = Path(__file__).resolve().parents[2]
    if config.invocation_params.dir.resolve() != root:
        raise pytest.UsageError(
            f"Run backend pytest from the repository root ({root}), "
            "for example: uv run pytest apps/api/tests/test_name.py"
        )
