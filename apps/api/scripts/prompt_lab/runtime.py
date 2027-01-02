"""Snapshot production settings and task-definition overrides without network reads."""

from copy import deepcopy
from importlib.util import find_spec
import json
import os
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from .errors import LabError
from .trees import git

AGENTS = ("assistant",)
SERVICE_BY_AGENT = {"assistant": "api"}

# Reader paths are relative to apps/api/app. Classify new names before replaying them.
APPLY_ENV = {
    "AIW_ASSISTANT_MAX_OUTPUT_TOKENS",  # providers/litellm_provider.py: LiteLLMProvider.workspace_turn.
    "AIW_MODEL_ASSISTANT",  # providers/model_catalog.py: default_model_for_agent.
    "AIW_MODEL_EVALUATOR",  # providers/model_catalog.py: default_model_for_agent.
    "AIW_PROVIDER_NUM_RETRIES",  # providers/litellm_provider.py: LiteLLMProvider.__init__.
    "AIW_PROVIDER_REQUEST_TIMEOUT_SECONDS",  # providers/litellm_provider.py: LiteLLMProvider.__init__.
}
LAB_ENV = {
    "AIW_ANALYTICS_DELIVERY_MODE",  # Lab owns analytics delivery; no external writes.
    "AIW_CLOUDWATCH_METRICS_ENABLED",  # Lab owns metric delivery; no CloudWatch client.
    "AIW_DATABASE_APPLICATION_NAME",  # Lab owns the scratch database connection identity.
    "AIW_DATABASE_MAX_OVERFLOW",  # Lab owns scratch database connection capacity.
    "AIW_DATABASE_OWNER_URL",  # Lab owns scratch migration credentials.
    "AIW_DATABASE_POOL_SIZE",  # Lab owns scratch database connection capacity.
    "AIW_DATABASE_URL",  # Lab owns scratch runtime credentials; no production database.
    "AIW_JWT_SIGNING_KEYS_SECRET_ID",  # Lab owns secret loading; no Secrets Manager target.
    "AIW_LITELLM_API_KEY",  # Lab owns provider authentication; never copy a production secret.
    "AIW_LITELLM_BASE_URL",  # Lab owns provider transport; never resolve deployment placeholders.
    "AIW_MANAGED_SECRETS_ENABLED",  # Lab owns startup; no Secrets Manager reads.
    "AIW_MANAGED_SECRETS_REGION",  # Lab owns secret loading; no AWS region.
    "AIW_MANAGED_SECRETS_REQUIRED",  # Lab owns startup; offline secrets are not required.
    "AIW_MODEL_PROVIDER",  # Lab owns provider construction and requires LiteLLM compatibility.
    "AIW_OBJECT_STORAGE_BACKEND",  # Lab owns artifact delivery; no S3 writes.
    "AIW_OBJECT_STORAGE_BUCKET",  # Lab owns artifact delivery; no external bucket.
    "AIW_OBJECT_STORAGE_REGION",  # Lab owns artifact delivery; no AWS region.
    "AIW_REDIS_URL",  # Lab owns rate-limit transport; conservatively prevent outside Redis access.
    "AIW_RUNTIME_ENV",  # Lab owns process safety; the production startup guards stay off.
    "AIW_SESSION_ARTIFACTS_DIR",  # Lab owns private worker files; assistant context reads names and columns, not paths.
    "AIW_TELEMETRY_ENABLED",  # Lab owns telemetry delivery; no exporter.
    "AIW_TELEMETRY_OTLP_ENDPOINT",  # Lab owns telemetry delivery; no collector target.
}
IGNORED_ENV = {
    "AIW_APP_BASE_URL",  # No agent path reads it; invite and portal links.
    "AIW_ASSESSMENT_TOKEN_SECRET",  # No agent path reads it; entry-token authentication.
    "AIW_BOOTSTRAP_AUTH_ENABLED",  # No agent path reads it; token endpoint and staff bootstrap.
    "AIW_BUILD_ID",  # No agent path reads it; deploy metadata.
    "AIW_DEDICATED_TENANT_DISPLAY_NAME",  # No agent path reads it; deployment metadata.
    "AIW_DEDICATED_TENANT_ID",  # No agent path reads it; outer job polling and entry routing.
    "AIW_DEDICATED_TENANT_SLUG",  # No agent path reads it; deployment metadata and staff bootstrap.
    "AIW_DEPLOY_TIER",  # No agent path reads it; deployment guards and operator routing.
    "AIW_DEV_PORTAL_ENABLED",  # No agent path reads it; development endpoints.
    "AIW_EMAIL_FROM",  # No agent path reads it; invitation delivery.
    "AIW_EMAIL_PROVIDER",  # No agent path reads it; invitation delivery.
    "AIW_FIXTURE_SCORING_ENABLED",  # Retired and read by nothing; older production task definitions still set it.
    "AIW_GIT_SHA",  # No agent path reads it; deployment/export metadata and disabled telemetry.
    "AIW_OPEN_ENTRY_ORG_SLUG",  # No agent path reads it; open-entry routing.
    "AIW_OPEN_ENTRY_RUN_ID",  # Retired; older production task definitions still set it.
    "AIW_OPEN_ENTRY_TENANT_ID",  # Retired; older production task definitions still set it.
    "AIW_PLATFORM_OPERATOR_EMAILS",  # No agent path reads it; operator authentication.
    "AIW_PLATFORM_OPERATOR_EMAIL_DOMAIN",  # No agent path reads it; operator authentication.
    "AIW_PLATFORM_OPERATOR_PASSWORD",  # No agent path reads it; operator authentication.
    "AIW_RAW_CONTENT_RETENTION_FLOOR",  # No agent path reads it; administrative purge guard.
    "AIW_RELEASE_TAG",  # No agent path reads it; feedback instance delivery metadata.
    "AIW_SESSION_EXECUTOR_BACKEND",  # Retired; older production task definitions still set it.
    "AIW_SES_REGION",  # No agent path reads it; invitation delivery.
    "AIW_SSO_ENABLED",  # No agent path reads it; staff sign-in.
    "AIW_STUDY_COMPLETION_CODE",  # No agent path reads it; study debrief routing.
    "AIW_STUDY_COMPLETION_REDIRECT_URL",  # No agent path reads it; study debrief routing.
    "AIW_STUDY_ENTRY_RUN_ID",  # No agent path reads it; study entry/debrief routing.
    "AIW_STUDY_SCORING_UNIT_SHA256",  # API startup check only.
    "AIW_STUDY_ENTRY_TENANT_ID",  # No agent path reads it; study-entry routing.
    "AIW_SYNTHETIC_STAGING",  # No agent path reads it; deployment guards and staff bootstrap.
    "AIW_TRUSTED_PROXY_HOPS",  # No agent path reads it; endpoint client-IP rate limiting.
    "AIW_WORKER_CONCURRENCY",  # No agent path reads it; worker job concurrency.
}

# Bindings record how run-specific values are supplied without persisting credentials.
# The default also permits manifest construction without any transport configuration.
LAB_VALUES = {
    "AIW_ANALYTICS_DELIVERY_MODE": "disabled",
    "AIW_CLOUDWATCH_METRICS_ENABLED": "false",
    "AIW_DATABASE_APPLICATION_NAME": "aiw-prompt-lab",
    "AIW_DATABASE_MAX_OVERFLOW": "0",
    "AIW_DATABASE_OWNER_URL": {"binding": "scratch.owner_url", "default": "sqlite:///:memory:"},
    "AIW_DATABASE_POOL_SIZE": "5",
    "AIW_DATABASE_URL": {"binding": "scratch.url", "default": "sqlite:///:memory:"},
    "AIW_JWT_SIGNING_KEYS_SECRET_ID": "",
    "AIW_LITELLM_API_KEY": {"binding": "AIW_LITELLM_API_KEY", "default": "prompt-lab-dry"},
    "AIW_LITELLM_BASE_URL": {"binding": "AIW_LITELLM_BASE_URL", "default": "http://prompt-lab.invalid"},
    "AIW_MANAGED_SECRETS_ENABLED": "false",
    "AIW_MANAGED_SECRETS_REGION": "",
    "AIW_MANAGED_SECRETS_REQUIRED": "false",
    "AIW_MODEL_PROVIDER": "litellm",
    "AIW_OBJECT_STORAGE_BACKEND": "disabled",
    "AIW_OBJECT_STORAGE_BUCKET": "",
    "AIW_OBJECT_STORAGE_REGION": "",
    "AIW_REDIS_URL": "",
    "AIW_RUNTIME_ENV": "dev",
    "AIW_SESSION_ARTIFACTS_DIR": {"binding": "scratch.artifacts_dir", "default": ""},
    "AIW_TELEMETRY_ENABLED": "false",
    "AIW_TELEMETRY_OTLP_ENDPOINT": "",
}


def production_environment(tree, production_sha):
    environment = {}
    for service in ("worker", "api"):
        source = f"{production_sha}:deploy/aws/ecs/task-definitions/{service}.json"
        try:
            task = json.loads(git(tree, "show", source))
        except LabError:
            # Distinguish a missing task definition from a bad revision or broken repository.
            git(tree, "rev-parse", "--verify", f"{production_sha}^{{commit}}")
            raise LabError("runtime_task_definition_missing", detail={"source": source}) from None
        container = next((row for row in task["containerDefinitions"] if row["name"] == service), None)
        if container is None:
            raise LabError("runtime_task_definition_missing", detail={"source": source})
        # Record absent lab controls too: safety must not depend on app defaults.
        classified = dict(
            apply={},
            lab={name: dict(production="absent", value=deepcopy(LAB_VALUES[name])) for name in sorted(LAB_ENV)},
            ignored=[],
        )
        environment[service] = classified
        for block in ("environment", "secrets"):
            for row in container.get(block, []):
                variable = row["name"]
                if not variable.startswith("AIW_"):
                    continue
                detail = dict(variable=variable, source=f"{source}#{block}")
                if variable not in APPLY_ENV | LAB_ENV | IGNORED_ENV:
                    raise LabError("runtime_env_unclassified", detail=detail)
                if variable in IGNORED_ENV:
                    classified["ignored"].append(variable)
                    continue
                value = row.get("value")
                unresolved = block == "secrets" or not isinstance(value, str) or "${" in value
                if variable in APPLY_ENV:
                    if unresolved:
                        raise LabError("runtime_env_unresolved", detail=detail)
                    classified["apply"][variable] = dict(value=value, source=detail["source"])
                    continue
                if variable == "AIW_MODEL_PROVIDER" and not unresolved and value != "litellm":
                    raise LabError("runtime_model_provider_unsupported", detail=detail)
                # Literal database/Redis URLs may carry credentials even outside ECS secrets.
                production = (
                    "secret"
                    if block == "secrets"
                    else "placeholder"
                    if unresolved
                    else "secret"
                    if variable
                    in {"AIW_DATABASE_URL", "AIW_DATABASE_OWNER_URL", "AIW_REDIS_URL", "AIW_LITELLM_API_KEY"}
                    else value
                )
                classified["lab"][variable]["production"] = production
        classified["ignored"].sort()
    return environment


def production_settings(production_sha, environment=None):
    from app.core import config

    fields = {
        key: config.Settings.model_fields[key]
        for key in (
            "model_assistant",
            "provider_request_timeout_seconds",
            "provider_num_retries",
            "assistant_max_output_tokens",
        )
    }
    by_variable = {f"AIW_{key.upper()}": key for key in fields}
    settings = {}
    tree = Path(config.__file__).resolve().parents[4]
    environment = production_environment(tree, production_sha) if environment is None else environment
    for service in ("worker", "api"):
        settings[service] = {key: field.default for key, field in fields.items()}
        for variable, row in environment[service]["apply"].items():
            if variable not in by_variable:
                continue
            key = by_variable[variable]
            try:
                settings[service][key] = TypeAdapter(fields[key].rebuild_annotation()).validate_python(row["value"])
            except ValidationError:
                raise LabError("runtime_env_invalid", detail={"variable": variable, "source": row["source"]}) from None
    return settings, environment


def build_runtime(production_sha: str, tenant_policy: dict | None = None, *, environment=None) -> dict:
    from app.core.config import get_settings
    from app.providers.litellm_provider import LiteLLMProvider
    from app.providers.model_catalog import DEFAULT_MODEL_BY_AGENT, MODEL_ID_ALIASES, resolve_required_model
    if find_spec("app.providers.tenant_ai_policy") is not None:
        from app.providers.tenant_ai_policy import _coerce_int
    else:
        from app.services.tenant_ai_provider import _coerce_int

    # Only a missing policy defaults to {}; a given value is checked before any dictionary operation.
    policy = {} if tenant_policy is None else tenant_policy
    valid = isinstance(policy, dict)
    # find_spec imports parents, so check the parent package first.
    tenancy = None
    if find_spec("app.schemas") is not None and find_spec("app.schemas.tenancy") is not None:
        from app.schemas import tenancy
    if valid and hasattr(tenancy, "TenantAIPolicy"):
        # Refuse what production refuses, and restore the validated policy.
        try:
            policy = tenancy.TenantAIPolicy.model_validate(policy).model_dump(exclude_none=True)
        except ValidationError:
            valid = False
    # The TenantAIPolicy keys. Older trees have no TenantAIPolicy, so this key check is all they get.
    allowed = {"model_provider", "model_id", "reasoning_effort", "thinking_budget_tokens"}
    # Raised after the handler, so the LabError carries no validation error on __context__.
    if not valid or set(policy) - allowed or (policy.get("model_provider") or "litellm") != "litellm":
        raise LabError("tenant_policy_invalid")
    # Construction validates routes and derives effort defaults without transport.
    os.environ.setdefault("AIW_LITELLM_BASE_URL", "http://prompt-lab.invalid")
    os.environ.setdefault("AIW_LITELLM_API_KEY", "prompt-lab-dry")
    get_settings.cache_clear()
    deployed, environment = production_settings(production_sha, environment)
    agents = {}
    for agent in AGENTS:
        settings = deployed[SERVICE_BY_AGENT[agent]]
        kind = "assistant"
        default_model = (settings["model_assistant"] or "").strip() or DEFAULT_MODEL_BY_AGENT["assistant"]
        model = policy.get("model_id") or default_model
        # Pin the catalog's gateway aliases offline; the lab reads no gateway model list.
        available = {alias for aliases in MODEL_ID_ALIASES.values() for alias in aliases if alias.startswith("nto.")}
        wire = resolve_required_model(available, model)
        if wire is None:
            raise LabError("runtime_wire_model_unavailable")
        provider = LiteLLMProvider(
            agent_type=kind,
            model_override=model,
            reasoning_effort=policy.get("reasoning_effort"),
            thinking_budget_tokens=_coerce_int(policy.get("thinking_budget_tokens")),
            request_timeout_seconds=settings["provider_request_timeout_seconds"],
            max_retries=settings["provider_num_retries"],
            available_models={wire},
            resolved_models_by_supported={model: wire},
        )
        agents[agent] = dict(
            model=model,
            route=wire,
            served_models=list(MODEL_ID_ALIASES[model]),
            kind=kind,
            reasoning_effort=provider.reasoning_effort,
            thinking_budget_tokens=provider.thinking_budget_tokens,
            request_timeout_seconds=provider._request_timeout_seconds,
            max_retries=provider.max_retries,
            max_output_tokens=settings["assistant_max_output_tokens"],
        )
    return dict(
        version=1,
        production_sha=production_sha,
        agents=agents,
        tenant_policy=policy,
        environment=environment,
        service_by_agent=SERVICE_BY_AGENT,
    )


def route_for(runtime: dict, agent: str) -> dict:
    try:
        route = deepcopy(runtime["agents"][agent])
        for field in (
            "model",
            "route",
            "reasoning_effort",
            "request_timeout_seconds",
            "max_retries",
            "max_output_tokens",
        ):
            route[field]
        return route
    except KeyError, TypeError:
        raise LabError("runtime_manifest_invalid") from None
