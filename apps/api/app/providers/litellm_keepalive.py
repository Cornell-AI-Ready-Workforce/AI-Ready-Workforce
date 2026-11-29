"""Shared LiteLLM startup: preserve its factory client and configure TCP probes."""

from typing import Any

from app.providers.tcp_keepalive import configure_tcp_keepalive


def install_litellm_keepalive() -> None:
    """Warm the SDK and configure its direct pool before any provider request."""
    import litellm
    from litellm.llms.openai.common_utils import BaseOpenAILLM

    if litellm.client_session is None:
        client: Any = BaseOpenAILLM._get_sync_http_client()
        configure_tcp_keepalive(client)
        litellm.client_session = client
