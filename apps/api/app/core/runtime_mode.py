from enum import StrEnum


class RuntimeMode(StrEnum):
    DEV = "dev"
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"
    TEST = "test"


class RuntimeModeConfigError(ValueError):
    """A runtime mode setting cannot be read safely."""


def parse_runtime_env(value: str | None) -> RuntimeMode:
    if value is None or value == "":
        return RuntimeMode.DEV
    try:
        return RuntimeMode(value)
    except ValueError:
        accepted = ", ".join(RuntimeMode)
        raise RuntimeModeConfigError(f"AIW_RUNTIME_ENV must be one of: {accepted}; got {value!r}") from None


def is_production(mode: RuntimeMode) -> bool:
    return mode == RuntimeMode.PRODUCTION


def parse_strict_env_bool(value: object) -> bool | None:
    if isinstance(value, bool):
        return value
    if not isinstance(value, str):
        return None
    normalized = value.strip()
    if normalized == "true":
        return True
    if normalized == "false":
        return False
    return None


def parse_synthetic_staging(value: object) -> bool:
    if value is None or value == "":
        return False
    parsed = parse_strict_env_bool(value)
    if parsed is None:
        raise RuntimeModeConfigError(f"AIW_SYNTHETIC_STAGING must be exactly true or false; got {value!r}")
    return parsed
