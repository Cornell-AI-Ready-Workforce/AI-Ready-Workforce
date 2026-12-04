"""Backend pytest runs from the repository root.

From apps/api a bare run also collects the PostgreSQL tenancy suite, which needs
its own database roles and fails with harness errors.
"""

import pytest


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    if hasattr(config, "workerinput"):
        return
    if config.invocation_params.dir != config.rootpath:
        raise pytest.UsageError(
            f"Run backend pytest from the repository root ({config.rootpath}), "
            "for example: uv run pytest apps/api/tests/test_name.py"
        )
