"""CLI wrapper: validate the runtime environment before booting.

The validation logic lives in :mod:`app.core.runtime_guard` (it is application
boot logic, not tooling). This script is the pre-boot check invoked by the
launch scripts, ECS task commands, and CI; ``app.main`` enforces the same guard
at import time so safety does not depend on this script being run.
"""

from __future__ import annotations

import sys

from app.core.runtime_guard import collect_runtime_env_failures


def main() -> int:
    failures = collect_runtime_env_failures()
    if failures:
        for failure in failures:
            print(f"runtime-env: FAIL ({failure})", file=sys.stderr)
        return 1

    print("runtime-env: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
