"""Read, write, and validate input files for AWS deployment rendering."""

import json
import os
import re
from collections.abc import Collection, Mapping
from pathlib import Path

WAIT_FILM_ALIASES = "AIW_WAIT_FILM_ALIASES"
WAIT_FILMS_DIR = Path(__file__).resolve().parents[3] / "apps/app/public/wait-films"


# The API template supplies these values even if the prior task omits them.
API_TEMPLATE_ENVIRONMENT_NAMES = frozenset(
    {
        "AIW_ASSESSMENT_PUBLIC_RATE_LIMIT",
        "AIW_STUDY_ENTRY_TENANT_ID",
        "AIW_STUDY_ENTRY_RUN_ID",
        "AIW_STUDY_SCORING_UNIT_SHA256",
        "AIW_OPEN_ENTRY_ORG_SLUG",
        "AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN",
        "AIW_SSO_ENABLED",
        "AIW_STUDY_COMPLETION_REDIRECT_URL",
        "AIW_STUDY_COMPLETION_CODE",
    }
)

class AwsServiceReleaseEnvError(RuntimeError):
    pass


class AwsTemplateRenderError(RuntimeError):
    pass


def study_release_values(live: Mapping[str, str]) -> dict[str, str]:
    """A code release must preserve an active study. Route changes happen separately."""
    keys = ("AIW_STUDY_ENTRY_RUN_ID", "AIW_STUDY_ENTRY_TENANT_ID", "AIW_STUDY_SCORING_UNIT_SHA256")
    values = {key: os.environ.get(key, "") for key in keys}
    if live.get("AIW_STUDY_ENTRY_RUN_ID"):
        for key in keys:
            # The first release with a scoring pin checks it against the database at startup.
            if key == "AIW_STUDY_SCORING_UNIT_SHA256" and key not in live:
                continue
            if not values[key] or values[key] != live.get(key):
                raise AwsServiceReleaseEnvError(f"live study differs: {key}. Check the study route before releasing.")
    if not re.fullmatch("[0-9a-f]{64}", values["AIW_STUDY_SCORING_UNIT_SHA256"]):
        raise AwsServiceReleaseEnvError("Set AIW_STUDY_SCORING_UNIT_SHA256 to the approved scoring unit digest")
    return values


def requested_sign_on() -> str:
    enabled = os.environ.get("AIW_SSO_ENABLED", "").strip() or "false"
    if enabled not in ("true", "false"):
        raise AwsServiceReleaseEnvError("AIW_SSO_ENABLED must be exactly true or false")
    return enabled


def api_sign_on_values(live_task_role: str, account_id: str) -> dict[str, str]:
    """The sign-on setting of this release and the task role that the API uses with it.

    Only the API's own role can read tenant sign-on secrets. A release with the setting
    off keeps the live role, so it does not need the new role to exist.
    """
    enabled = requested_sign_on()
    own_role = f"arn:aws:iam::{account_id}:role/aiw-staging-api-task"
    return {
        "AIW_SSO_ENABLED": enabled,
        "AIW_API_TASK_ROLE_ARN": own_role if enabled == "true" else live_task_role,
    }


def validate_sign_on(values: Mapping[str, str]) -> None:
    enabled = values.get("AIW_SSO_ENABLED")
    if enabled not in (None, "", "true", "false"):
        raise AwsTemplateRenderError("AIW_SSO_ENABLED must be exactly true or false")
    if enabled == "true" and not values.get("AIW_API_TASK_ROLE_ARN", "").endswith(":role/aiw-staging-api-task"):
        raise AwsTemplateRenderError("AIW_SSO_ENABLED=true requires the API task role aiw-staging-api-task")
    worker_role = values.get("AIW_ECS_TASK_ROLE_ARN", "")
    if worker_role and not worker_role.endswith(":role/aiw-staging-runtime-task"):
        raise AwsTemplateRenderError("AIW_ECS_TASK_ROLE_ARN must be the worker role aiw-staging-runtime-task")


def load_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        raise AwsTemplateRenderError(f"env file not found: {path}")
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] == '"':
            try:
                value = json.loads(value)
            except json.JSONDecodeError as exc:
                raise AwsTemplateRenderError(
                    f"invalid JSON-quoted value for {key}"
                ) from exc
        elif len(value) >= 2 and value[0] == value[-1] == "'":
            value = value[1:-1]
        values[key] = value
    return values


def write_env_file(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(
            f"{name}={json.dumps(value, ensure_ascii=False)}\n"
            for name, value in sorted(values.items())
        ),
        encoding="utf-8",
    )


def read_render_env_deviations(raw: str) -> list[dict[str, str]]:
    try:
        deviations = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AwsTemplateRenderError("invalid AIW_SERVICE_ENV_DEVIATIONS JSON") from exc
    if not isinstance(deviations, list) or any(
        not isinstance(entry, dict)
        or entry.get("service") not in ("api", "worker", "app")
        or entry.get("action") not in ("carry", "drop")
        or not isinstance(entry.get("name"), str)
        or (entry["action"] == "carry" and not isinstance(entry.get("value"), str))
        for entry in deviations
    ):
        raise AwsTemplateRenderError("invalid AIW_SERVICE_ENV_DEVIATIONS entries")
    if any(entry["service"] == "app" and entry["name"] == WAIT_FILM_ALIASES for entry in deviations):
        raise AwsTemplateRenderError(f"app env deviation {WAIT_FILM_ALIASES} is contract-owned")
    if any(
        entry["service"] == "api"
        and entry["name"] == "AIW_SKIP_STARTUP_PROBE"
        and entry["action"] == "carry"
        for entry in deviations
    ):
        raise AwsTemplateRenderError("AIW_SKIP_STARTUP_PROBE cannot be carried into the production API")
    return deviations


def validate_wait_film_aliases(value: str) -> None:
    message = f"{WAIT_FILM_ALIASES} must be a JSON object with non-empty string keys and values"
    try:
        aliases = json.loads(value)
    except (ValueError, RecursionError):
        raise AwsTemplateRenderError(message) from None
    if not isinstance(aliases, dict) or any(
        not key or not isinstance(film, str) or not film for key, film in aliases.items()
    ):
        raise AwsTemplateRenderError(message)

    try:
        names = {
            path.stem for path in WAIT_FILMS_DIR.iterdir() if path.suffix == ".svg" and path.is_file()
        }
    except OSError as exc:
        raise AwsTemplateRenderError(
            f"{WAIT_FILM_ALIASES} cannot read wait-film folder {WAIT_FILMS_DIR}"
        ) from exc
    for film in aliases.values():
        if film not in names:
            available = ", ".join(sorted(names)) or "(none)"
            raise AwsTemplateRenderError(
                f"{WAIT_FILM_ALIASES} target {film!r} is not a wait film. "
                f"Available film names are {available}."
            )


def placeholder_value(value: str) -> bool:
    lowered = value.strip().lower()
    if not lowered:
        return True
    return (
        "replace" in lowered
        or "example.com" in lowered
        or "example-" in lowered
        or "123456789012" in lowered
    )


def load_env_deviations(path: Path | None, services: Collection[str]) -> dict[str, dict[str, str]]:
    if path is None:
        return {}
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AwsServiceReleaseEnvError(f"cannot read --env-deviations: {path}") from exc
    if not isinstance(entries, list):
        raise AwsServiceReleaseEnvError("--env-deviations must contain a JSON list")
    deviations: dict[str, dict[str, str]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"service", "name", "action"}:
            raise AwsServiceReleaseEnvError("each env deviation requires service, name, and action only")
        service, name, action = entry["service"], entry["name"], entry["action"]
        if not isinstance(service, str) or service not in services:
            raise AwsServiceReleaseEnvError("env deviation service must be api, worker, or app")
        if not isinstance(name, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) is None:
            raise AwsServiceReleaseEnvError("env deviation name must be an environment variable name")
        if action not in ("carry", "drop"):
            raise AwsServiceReleaseEnvError("env deviation action must be carry or drop")
        names = deviations.setdefault(service, {})
        if name in names:
            raise AwsServiceReleaseEnvError(f"duplicate env deviation for {service} {name}")
        names[name] = action
    return deviations
