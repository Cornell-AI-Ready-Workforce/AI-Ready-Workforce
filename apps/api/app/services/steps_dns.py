"""Bound the DNS caller's wait; the daemon resolver can finish after its deadline."""

import socket
import threading
from collections.abc import Callable
from concurrent.futures import Future


class DNSResolutionError(OSError):
    """A DNS failure, distinguished from connect failures without logging input text."""


def resolve(host: str, port: int, end: float, monotonic: Callable[[], float]) -> list[tuple]:
    if end <= monotonic():
        raise TimeoutError("timed out")
    result: Future[list[tuple]] = Future()

    def lookup() -> None:
        try:
            addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except Exception as exc:
            error = DNSResolutionError("DNS lookup failed")
            error.__cause__ = exc
            result.set_exception(error)
        else:
            result.set_result(addresses)

    # getaddrinfo cannot be cancelled. A timed-out caller leaves this daemon to
    # finish under the system resolver's own policy; no data socket is opened here.
    threading.Thread(target=lookup, daemon=True, name="steps-dns").start()
    return result.result(timeout=max(0.0, end - monotonic()))
