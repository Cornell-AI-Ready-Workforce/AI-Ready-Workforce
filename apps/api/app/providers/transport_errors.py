"""Transport exceptions from both HTTP client families.

openai 3 transports on httpx2, while LiteLLM still injects legacy httpx
clients, so a provider failure can carry either family as its cause.
"""

import httpx
import httpx2
from openai import APITimeoutError

TIMEOUTS = (TimeoutError, APITimeoutError, httpx.TimeoutException, httpx2.TimeoutException)
# NetworkError covers connect, read, write and close failures; httpx2 2.18.1 raises
# ReadError for a TLS connection that drops while a response is read.
CONNECTION_FAILURES = (ConnectionError, httpx.NetworkError, httpx.RemoteProtocolError,
                       httpx2.NetworkError, httpx2.RemoteProtocolError)
