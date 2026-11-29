from __future__ import annotations

import hashlib
import json
from typing import Any


_TRANSPORT_KEYS = frozenset(
    {
        "api_key",
        "base_url",
        "custom_llm_provider",
        "extra_headers",
        "headers",
        "max_retries",
        "num_retries",
        "stream",
        "stream_options",
        "timeout",
    }
)


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def normalize_request_params(request_kwargs: dict[str, Any]) -> dict[str, Any]:
    """Return the canonical semantic request fields other than model/messages."""
    params = {
        key: value
        for key, value in request_kwargs.items()
        if key not in _TRANSPORT_KEYS and key not in {"model", "messages"}
    }
    return json.loads(_canonical_json(params))


def compute_request_fingerprint(request_kwargs: dict[str, Any]) -> str:
    """Hash the output-affecting request fields into a stable replay key."""
    semantic_request = {
        "model": request_kwargs.get("model"),
        "messages": request_kwargs.get("messages"),
        "request_params": normalize_request_params(request_kwargs),
    }
    return hashlib.sha256(_canonical_json(semantic_request).encode("utf-8")).hexdigest()
