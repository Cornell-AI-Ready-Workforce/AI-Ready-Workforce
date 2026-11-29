"""Own gate subprocess groups until completion, cancellation, or timeout."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Iterator


LANE_TIMEOUTS = {"light": 300, "frontend": 600, "backend": 900, "scoring": 600, "tenancy": 900}


@dataclass
class Step:
    command: str
    cwd: Path
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class Result:
    lane: str
    status: str
    seconds: float = 0
    reason: str = ""


@dataclass
class Stop:
    number: int = 0
    failure: str = ""

    def request(self, number: int, frame: object) -> None:
        self.number = number

    @property
    def requested(self) -> bool:
        return self.number != 0 or bool(self.failure)

    @property
    def reason(self) -> str:
        return f"interrupted by {signal.Signals(self.number).name}" if self.number else self.failure


@contextmanager
def handle_signals() -> Iterator[Stop]:
    # Linux must adopt orphaned grandchildren so waitpid can reap them before unlock.
    # https://man7.org/linux/man-pages/man2/PR_SET_CHILD_SUBREAPER.2const.html
    if sys.platform == "linux":
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(36, 1, 0, 0, 0) != 0:  # PR_SET_CHILD_SUBREAPER
            raise OSError(ctypes.get_errno(), "cannot become a child subreaper")
    stop = Stop()
    previous = {number: signal.signal(number, stop.request)
                for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)}
    try:
        yield stop
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def live_group_members(pid: int) -> list[int]:
    output = subprocess.check_output(
        ["/bin/ps", "-axo", "pid=,pgid=,uid=,stat="], text=True, timeout=5,
    )
    members = []
    for line in output.splitlines():
        member, group, uid, state = line.split()
        if int(group) == pid and int(uid) == os.geteuid() and not state.startswith("Z"):
            members.append(int(member))
    return members


def group_exists(pid: int) -> bool:
    try:
        os.killpg(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        # Darwin returns EPERM when the group contains only zombies. Foreign members are not ours to kill.
        return bool(live_group_members(pid))


def signal_group(pid: int, number: int) -> None:
    try:
        os.killpg(pid, number)
    except ProcessLookupError:
        pass
    except PermissionError:
        for member in live_group_members(pid):
            try:
                os.kill(member, number)
            except ProcessLookupError:
                pass


def finish_group(process: subprocess.Popen) -> None:
    if group_exists(process.pid):
        signal_group(process.pid, signal.SIGTERM)
    kill_at = time.monotonic() + 2
    killed = False
    while True:
        process.poll()
        if process.returncode is not None:
            try:
                while os.waitpid(-process.pid, os.WNOHANG)[0]:
                    pass
            except ChildProcessError:
                pass
        if not group_exists(process.pid):
            break
        if time.monotonic() >= kill_at and not killed:
            signal_group(process.pid, signal.SIGKILL)
            killed = True
        time.sleep(0.01)
    process.wait()


def run_lane(lane: str, steps: list[Step], folder: Path, stop: Stop, skip: str = "", failure: str = "") -> Result:
    started = time.monotonic()
    limit = LANE_TIMEOUTS[lane]
    with (folder / f"{lane}.log").open("w") as log:
        if stop.requested:
            failure = stop.reason
        if skip and not failure:
            log.write(f"SKIPPED: {skip}\n")
            return Result(lane, "SKIPPED", reason=skip)
        for step in steps:
            if failure:
                break
            if stop.requested:
                failure = stop.reason
                break
            if time.monotonic() - started >= limit:
                failure = f"timeout after {limit:g} s"
                break
            log.write(f"$ {step.command}\n")
            log.flush()
            env = dict(os.environ)
            if lane in {"backend", "scoring", "tenancy"}:
                env = {name: value for name, value in env.items() if not name.startswith("AIW_")
                       or name in {"AIW_TEST_ADMIN_URL", "AIW_TENANCY_TEST_ADMIN_URL"}}
            env.update(step.env)
            for name in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
                env.pop(name, None)
            try:
                process = subprocess.Popen(
                    ["bash", "-eo", "pipefail", "-c", step.command], cwd=step.cwd, env=env,
                    stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                )
            except OSError as exc:
                failure = str(exc)
                break
            try:
                while process.poll() is None:
                    if stop.requested:
                        failure = stop.reason
                        break
                    if time.monotonic() - started >= limit:
                        failure = f"timeout after {limit:g} s"
                        break
                    time.sleep(0.05)
            finally:
                finish_group(process)
            log.write(f"exit {process.returncode}\n")
            if stop.requested:
                failure = stop.reason
            if failure:
                break
            if process.returncode:
                failure = f"exit {process.returncode}: {step.command}"
                break
        if failure:
            log.write(f"FAIL: {failure}\n")
    return Result(lane, "FAIL" if failure else "PASS", time.monotonic() - started, failure)
