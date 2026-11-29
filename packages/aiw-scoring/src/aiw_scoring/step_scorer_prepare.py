"""Load the lab LiteLLM credentials."""

import os
import urllib.parse
from pathlib import Path

ENV_NAMES = ("AIW_LAB_LITELLM_BASE_URL", "AIW_LAB_LITELLM_API_KEY")


def credentials(path: Path) -> tuple[str, str]:
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip().removeprefix("export ")
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name.strip() in ENV_NAMES:
            values[name.strip()] = value
    values.update({name: os.environ[name] for name in ENV_NAMES if name in os.environ})
    if any(not values.get(name) for name in ENV_NAMES):
        raise ValueError("base URL and API key are required")
    base, key = (values[name] for name in ENV_NAMES)
    url = urllib.parse.urlsplit(base)
    if (
        url.scheme not in ("http", "https")
        or not url.netloc
        or any((url.username, url.password, url.query, url.fragment))
    ):
        raise ValueError("invalid base URL")
    if "\n" in key or "\r" in key:
        raise ValueError("invalid API key")
    return base.rstrip("/"), key
