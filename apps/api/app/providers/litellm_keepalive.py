"""Shared LiteLLM startup: preserve its factory client and configure TCP probes."""

import logging
from typing import Any

from app.providers.tcp_keepalive import configure_tcp_keepalive


def install_litellm_keepalive() -> None:
    """Warm the SDK and configure its direct pool before any provider request."""
    import litellm
    # Loaded lazily since LiteLLM 1.114. Load it here, or the first priced call imports it on a request thread.
    import litellm.cost_calculator
    from litellm.llms.openai.common_utils import BaseOpenAILLM

    # LiteLLM 1.114 stopped quieting httpx, which logs one INFO line per provider request.
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    # Gateway route names otherwise print a "Provider List" banner to stdout on each lookup.
    litellm.suppress_debug_info = True
    if litellm.client_session is None:
        client: Any = BaseOpenAILLM._get_sync_http_client()
        configure_tcp_keepalive(client)
        litellm.client_session = client
