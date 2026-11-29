"""Cancellation signals and owned CLI process groups."""

import os
import signal
import subprocess
import threading
import time
from contextlib import contextmanager


class Cancelled(Exception):
    """An owned scoring call was cancelled without returning evidence."""


@contextmanager
def cancellation_signals(cancelled):
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for signum in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            if signum == signal.SIGHUP and signal.getsignal(signum) == signal.SIG_IGN:
                continue
            previous[signum] = signal.signal(signum, lambda *_: cancelled.set())
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def stop_process(process):
    """TERM the group, allow wrapper cleanup, then kill surviving descendants."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        deadline = time.monotonic() + 10
        while True:
            process.poll()  # Reap the leader; its descendants can still be cleaning up.
            try:
                os.killpg(process.pid, 0)
            except ProcessLookupError:
                break
            except PermissionError:
                pass  # macOS can report EPERM while the last group member is a zombie.
            if time.monotonic() >= deadline:
                break
            time.sleep(0.05)
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait()


def communicate(argv, *, prompt, cwd, timeout, cancelled):
    """Drain both pipes while polling cancellation; never leave a child group behind."""
    if cancelled.is_set():
        raise Cancelled
    process = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        cwd=cwd,
        start_new_session=True,
    )
    start = time.monotonic()
    pending_input = prompt
    try:
        while True:
            if cancelled.is_set():
                raise Cancelled
            remaining = timeout - (time.monotonic() - start)
            if remaining <= 0:
                raise subprocess.TimeoutExpired(argv, timeout)
            try:
                stdout, stderr = process.communicate(
                    input=pending_input, timeout=min(0.05, remaining)
                )
                return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                pending_input = None
    finally:
        stop_process(process)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                stream.close()
