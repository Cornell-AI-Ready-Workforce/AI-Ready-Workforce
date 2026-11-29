"""Real signals and fake CLI process trees; no installed models run."""

import contextlib
import os
import signal
import subprocess
import sys
import threading
import time

import pytest


def wait_for(predicate, timeout=5):
    end = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= end:
            pytest.fail("fake CLI state did not arrive before deadline")
        threading.Event().wait(0.01)


def gone(pid):
    try:
        os.kill(pid, 0)
        return False
    except ProcessLookupError:
        return True


@pytest.mark.parametrize("fail", [False, True])
def test_cancellation_signals_restore_handlers_even_on_error(fail):
    from aiw_scoring.scorer_execution import cancellation_signals

    previous = {s: signal.getsignal(s) for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        with pytest.raises(ValueError) if fail else contextlib.nullcontext():
            with cancellation_signals(threading.Event()):
                if fail:
                    raise ValueError("synthetic worker failure")
        assert {s: signal.getsignal(s) for s in previous} == previous
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def test_group_cleanup_waits_for_descendant_after_leader_exits(tmp_path):
    from aiw_scoring.scorer_execution import stop_process

    worker = """
import os, signal, subprocess, sys, time
from pathlib import Path
root = Path(sys.argv[1])
model = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'],
                         start_new_session=True)
def cleanup(*_):
    time.sleep(.25)
    os.killpg(model.pid, signal.SIGTERM)
    model.wait()
    (root / 'cleaned').write_text('yes')
    raise SystemExit(0)
signal.signal(signal.SIGTERM, cleanup)
(root / 'worker.pid').write_text(str(os.getpid()))
(root / 'model.pid').write_text(str(model.pid))
time.sleep(30)
"""
    leader = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import subprocess,sys,time; "
            "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); time.sleep(30)",
            worker,
            str(tmp_path),
        ],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        # write_text creates the file before it writes the pid; wait for the pid itself.
        wait_for(lambda: (tmp_path / "model.pid").exists() and (tmp_path / "model.pid").read_text())
        stop_process(leader)
        assert leader.poll() is not None
        assert (tmp_path / "cleaned").read_text() == "yes"
        assert gone(int((tmp_path / "model.pid").read_text()))
    finally:
        try:
            os.killpg(leader.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        leader.wait()
        if (tmp_path / "model.pid").exists() and (tmp_path / "model.pid").read_text():
            try:
                os.killpg(int((tmp_path / "model.pid").read_text()), signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_group_sigkill_reaps_term_ignoring_descendant(tmp_path, monkeypatch):
    from aiw_scoring import scorer_execution as execution

    child = """
import os, signal, sys, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path(sys.argv[1]).write_text(str(os.getpid()))
time.sleep(30)
"""
    pidfile = tmp_path / "child.pid"
    leader = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import subprocess,sys,time; "
            "subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]); time.sleep(30)",
            child,
            str(pidfile),
        ],
        start_new_session=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_for(pidfile.exists)
        # Advance only the cleanup deadline; TERM and KILL still act on real processes.
        ticks = iter(range(1000))
        with monkeypatch.context() as patch:
            patch.setattr(execution.time, "monotonic", lambda: next(ticks))
            execution.stop_process(leader)
        assert leader.poll() is not None
        wait_for(lambda: gone(int(pidfile.read_text())), timeout=1)
    finally:
        try:
            os.killpg(leader.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        leader.wait()
