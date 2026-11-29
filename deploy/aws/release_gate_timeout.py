"""Bound a gate subprocess and its descendants using the remaining gate budget."""

import os
import signal
import subprocess
import sys
import time


def stop_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def run_bounded(seconds: float, command: list[str]) -> int:
    deadline = time.monotonic() + seconds
    if seconds <= 0:
        return 124
    with subprocess.Popen(command, start_new_session=True) as process:
        try:
            status = process.wait(timeout=max(0, deadline - time.monotonic()))
            if time.monotonic() >= deadline:
                status = 124
        except subprocess.TimeoutExpired:
            status = 124
        except BaseException:
            stop_group(process)
            raise
        if status == 124:
            stop_group(process)
        return status if status >= 0 else 128 - status


if __name__ == "__main__":
    raise SystemExit(run_bounded(float(sys.argv[1]), sys.argv[2:]))
