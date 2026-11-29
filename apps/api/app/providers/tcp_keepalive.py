"""The existing TCP probe policy for direct model-client pools."""

import socket
from typing import Any


def configure_tcp_keepalive(client: Any) -> None:
    socket_options = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)]
    for option, value in (
        (getattr(socket, "TCP_KEEPIDLE", getattr(socket, "TCP_KEEPALIVE", None)), 60),
        (getattr(socket, "TCP_KEEPINTVL", None), 30),
        (getattr(socket, "TCP_KEEPCNT", None), 3),
    ):
        if option is not None:
            socket_options.append((socket.IPPROTO_TCP, option, value))
    pool = client._transport._pool
    # Read first: assignment alone could silently create a renamed vendor field.
    _ = pool._socket_options
    pool._socket_options = socket_options
