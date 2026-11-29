"""Transport exceptions from both HTTP client families.

openai 3 transports on httpx2, while LiteLLM still injects legacy httpx
clients, so a provider failure can carry either family as its cause.
"""

import httpx
import httpx2
from openai import APITimeoutError

TIMEOUTS = (TimeoutError, APITimeoutError, httpx.TimeoutException, httpx2.TimeoutException)
CONNECTION_FAILURES = (ConnectionError, httpx.ConnectError, httpx.RemoteProtocolError,
                       httpx2.ConnectError, httpx2.RemoteProtocolError)
