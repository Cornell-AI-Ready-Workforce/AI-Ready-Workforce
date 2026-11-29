#!/usr/bin/env python
"""Wait for the local API and an authenticated, healthy worker heartbeat."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys
import time

API_ROOT = Path(__file__).resolve().parents[1]
if str(API_ROOT) not in sys.path:
    sys.path.insert(0, str(API_ROOT))

from scripts.generation_tooling import add_connection_arguments, client_from_args


def _connection_startup_error(error: BaseException) -> bool:
    while error is not None:
        if isinstance(error, (ConnectionRefusedError, ConnectionResetError)):
            return True
        error = error.__cause__ or error.__context__
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_connection_arguments(parser)
    parser.add_argument("--started-at", type=datetime.fromisoformat, default=datetime.now(timezone.utc))
    args = parser.parse_args()
    deadline = time.monotonic() + 120
    client = None
    last_error = "no worker heartbeat received"
    while time.monotonic() < deadline:
        try:
            if client is None:
                client = client_from_args(args)
            health = client.get("/v1/workers/health", step="wait for worker health")
            if health["overall_status"] == "ok" and any(
                worker["status"] == "ok"
                and datetime.fromisoformat(worker["last_seen_at"]) >= args.started_at
                for worker in health["workers"]
            ):
                print("[demo-stack] API and worker ready", flush=True)
                return 0
            last_error = "worker health is not ok or no heartbeat is newer than stack startup"
        except (RuntimeError, ValueError, KeyError, TypeError) as exc:
            last_error = str(exc)
            if not _connection_startup_error(exc):
                print(f"[demo-stack] Worker readiness failed: {exc}", file=sys.stderr)
                return 1
        time.sleep(1)
    print(f"[demo-stack] Worker health did not become ready within 120 seconds: {last_error}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
