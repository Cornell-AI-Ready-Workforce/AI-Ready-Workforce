"""Shared stop reason and transport health for one worker pool."""

import threading


class RunControl:
    def __init__(self):
        self.lock = threading.RLock()
        self.cancelled = threading.Event()
        self.reason = "cancelled"
        self.transport_failures = 0

    def stop(self, reason):
        with self.lock:
            if self.reason != "code_failure":
                self.reason = reason
            self.cancelled.set()

    def attempt_finished(self, failed, fatal=None):
        with self.lock:
            self.transport_failures = self.transport_failures + 1 if failed else 0
            if fatal or self.transport_failures >= 32:
                self.stop(fatal or "transport_circuit_open")
